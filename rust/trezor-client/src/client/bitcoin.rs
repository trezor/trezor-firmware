use super::{Trezor, TrezorResponse};
use crate::{
    error::Result,
    flows::sign_tx::{self, SignTxProgress},
    protos, requests, responses,
};
use bitcoin::{bip32, network::Network, psbt, secp256k1::ecdsa::RecoverableSignature, Address};

pub use crate::protos::InputScriptType;

impl Trezor {
    pub fn get_public_key(
        &mut self,
        path: &bip32::DerivationPath,
        network: Network,
        show_display: bool,
    ) -> Result<TrezorResponse<'_, bip32::Xpub, protos::PublicKey>> {
        let req = requests::get_public_key(path, network, show_display);
        self.call(req, Box::new(|_, m| responses::public_key(&m)))
    }

    //TODO(stevenroose) multisig
    pub fn get_address(
        &mut self,
        path: &bip32::DerivationPath,
        script_type: InputScriptType,
        network: Network,
        show_display: bool,
    ) -> Result<TrezorResponse<'_, Address, protos::Address>> {
        let req = requests::get_address(path, script_type, network, show_display);
        self.call(req, Box::new(|_, m| responses::address(&m)))
    }

    pub fn sign_tx(
        &mut self,
        psbt: &psbt::Psbt,
        network: Network,
    ) -> Result<TrezorResponse<'_, SignTxProgress<'_>, protos::TxRequest>> {
        let change = sign_tx::change_outputs(self, psbt, network)?;
        let req = requests::sign_tx(&psbt.unsigned_tx, network);
        self.call(req, Box::new(move |c, m| Ok(SignTxProgress::new(c, m, change.clone()))))
    }

    /// Sign `message`, normalized to Unicode NFC, with the key at `path`.
    pub fn sign_message(
        &mut self,
        message: String,
        path: &bip32::DerivationPath,
        script_type: InputScriptType,
        network: Network,
    ) -> Result<TrezorResponse<'_, (Address, RecoverableSignature), protos::MessageSignature>> {
        let message = crate::utils::nfc_normalize(&message);
        let req = requests::sign_message(message.as_bytes(), path, script_type, network);
        self.call(req, Box::new(|_, m| responses::message_signature(&m)))
    }
}
