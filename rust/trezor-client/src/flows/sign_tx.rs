//! Logic to handle the sign_tx command flow.

use crate::{
    client::*,
    error::{Error, Result},
    protos::{self, tx_request::RequestType as TxRequestType, InputScriptType, OutputScriptType},
    requests, responses, utils,
};
use bitcoin::{
    bip32::{ChildNumber, DerivationPath, Fingerprint, KeySource, Xpub},
    psbt,
    secp256k1::{PublicKey, Secp256k1},
    CompressedPublicKey, Network, Script, ScriptBuf, TapLeafHash, Transaction, TxIn, TxOut,
};
use std::collections::BTreeMap;
use tracing::{debug, trace};

/// The account of the inputs of the transaction being signed, in which the device can create
/// outputs itself from the path of their key, so that the user does not need to confirm them.
///
/// The device only hides outputs in the account of all inputs, see `change_detector.py` in core
/// and `is_change_output` in legacy. All other outputs are sent as addresses for the user to
/// confirm, also those that pay to the device in another account.
#[derive(Clone, Debug)]
pub(crate) struct ChangeAccount {
    /// The fingerprint of the root key of the device.
    fingerprint: Fingerprint,
    path: DerivationPath,
    /// The extended public key of the device for the account.
    xpub: Xpub,
}

impl ChangeAccount {
    /// The path of the key of output `index` of `psbt` and the script type of the output, if it
    /// is change, i.e. the PSBT attributes its key in this account to the device, by the
    /// fingerprint of its root key.
    ///
    /// Such an output must pay to the key of the device at that path, otherwise the PSBT is
    /// invalid. The fingerprint alone does not prove it, e.g. with a buggy or malicious
    /// coordinator, and the device would pay to its own key instead of the output script,
    /// without showing the output.
    pub(crate) fn change_output<'a>(
        &self,
        psbt: &'a psbt::Psbt,
        index: usize,
    ) -> Result<Option<(&'a DerivationPath, OutputScriptType)>> {
        let Some(output) = account_output(psbt, index, self.path.as_ref()) else {
            return Ok(None);
        };
        if output.fingerprint != self.fingerprint {
            debug!("Output {index} has a key of another wallet.");
            return Ok(None);
        }
        let secp = Secp256k1::verification_only();
        let key = self.xpub.derive_pub(&secp, &output.relative_path)?.public_key;
        if device_script(&key, output.script_type).as_deref() != Some(output.script) {
            return Err(Error::InvalidPsbt(format!(
                "output {index} does not pay to the key of the device at {}",
                output.path
            )));
        }
        Ok(Some((output.path, output.script_type)))
    }
}

/// The account of the inputs of `psbt`, if the PSBT attributes the key of any output in it to
/// the device. Fails if such an output does not pay to the device, before signing starts.
pub(crate) fn change_account(
    client: &mut Trezor,
    psbt: &psbt::Psbt,
    network: Network,
) -> Result<Option<ChangeAccount>> {
    // Ask the device only if there can be any change.
    let Some(path) = inputs_account(psbt)? else {
        return Ok(None);
    };
    let outputs = 0..psbt.unsigned_tx.output.len();
    let fingerprints: Vec<_> = outputs
        .clone()
        .filter_map(|index| account_output(psbt, index, path.as_ref()))
        .map(|output| output.fingerprint)
        .collect();
    if fingerprints.is_empty() {
        return Ok(None);
    }
    let Some(fingerprint) = root_fingerprint(client)? else {
        return Ok(None);
    };
    if !fingerprints.contains(&fingerprint) {
        return Ok(None);
    }
    let Some(xpub) = account_xpub(client, &path, network)? else {
        return Ok(None);
    };
    let account = ChangeAccount { fingerprint, path, xpub };
    // The outputs are checked again when the device requests them, see `tx_ack`.
    for index in outputs {
        account.change_output(psbt, index)?;
    }
    Ok(Some(account))
}

/// The account of the keys of all inputs, `None` if they are in different accounts.
fn inputs_account(psbt: &psbt::Psbt) -> Result<Option<DerivationPath>> {
    let mut account = None;
    for index in 0..psbt.unsigned_tx.input.len() {
        let (_, psbt_input, spent) = input_with_utxo(psbt, index)?;
        let origin = key_origin(
            &spent.script_pubkey,
            &psbt_input.bip32_derivation,
            &psbt_input.tap_key_origins,
        );
        let Some((input_account, _)) = origin.and_then(|(_, path)| split_account(path)) else {
            return Ok(None);
        };
        match account {
            None => account = Some(input_account),
            Some(account) if account == input_account => {}
            Some(_) => return Ok(None),
        }
    }
    Ok(account.map(DerivationPath::from))
}

/// Split `path` into the account and the rest, i.e. the chain and the index of the key. `None`
/// if the path is too short to have an account.
fn split_account(path: &DerivationPath) -> Option<(&[ChildNumber], &[ChildNumber])> {
    let path = path.as_ref();
    let account_len = path.len().checked_sub(2).filter(|len| *len > 0)?;
    Some(path.split_at(account_len))
}

/// An output whose key the PSBT places in an account.
struct AccountOutput<'a> {
    script: &'a Script,
    script_type: OutputScriptType,
    /// The fingerprint of the root key of the wallet of the key, according to the PSBT.
    fingerprint: Fingerprint,
    path: &'a DerivationPath,
    /// The path of the key relative to the account.
    relative_path: &'a [ChildNumber],
}

/// Output `index` of `psbt` if it has a single key in `account`, at a path that can be derived
/// from the public key of the account.
fn account_output<'a>(
    psbt: &'a psbt::Psbt,
    index: usize,
    account: &[ChildNumber],
) -> Option<AccountOutput<'a>> {
    let script = psbt.unsigned_tx.output.get(index)?.script_pubkey.as_script();
    let psbt_output = psbt.outputs.get(index)?;
    let (fingerprint, path) =
        key_origin(script, &psbt_output.bip32_derivation, &psbt_output.tap_key_origins)?;
    let (_, script_type) = script_types(script, psbt_output.redeem_script.as_ref())?;
    let (output_account, relative_path) = split_account(path)?;
    // The device never hides an output with a hardened chain or index anyway.
    let derivable = relative_path.iter().all(ChildNumber::is_normal);
    (output_account == account && derivable).then_some(AccountOutput {
        script,
        script_type,
        fingerprint: *fingerprint,
        path,
        relative_path,
    })
}

/// The fingerprint of the root key of the device, `None` if the device does not provide it.
///
/// Like `GET_ROOT_FINGERPRINT_MESSAGE` in trezorlib, this is the parent fingerprint of `m/0'`,
/// `PublicKey.root_fingerprint` is missing in older firmware.
pub(crate) fn root_fingerprint(client: &mut Trezor) -> Result<Option<Fingerprint>> {
    let mut req = protos::GetPublicKey::new();
    req.address_n = vec![ChildNumber::from_hardened_idx(0)?.into()];
    req.set_show_display(false);
    req.set_ignore_xpub_magic(true);
    req.set_ecdsa_curve_name("secp256k1".to_owned());
    let key = device_public_key(client, req)?;
    Ok(key.and_then(|key| key.node.fingerprint).map(|f| Fingerprint::from(f.to_be_bytes())))
}

/// The extended public key of the device for `account`, `None` if the device does not provide
/// it.
fn account_xpub(
    client: &mut Trezor,
    account: &DerivationPath,
    network: Network,
) -> Result<Option<Xpub>> {
    let req = requests::get_public_key(account, network, false);
    device_public_key(client, req)?.map(|key| responses::public_key(&key)).transpose()
}

/// The response of the device to `req`, `None` if the device refuses it or the user would need
/// to confirm it.
fn device_public_key(
    client: &mut Trezor,
    req: protos::GetPublicKey,
) -> Result<Option<protos::PublicKey>> {
    let confirm = match client.call(req, Box::new(|_, key: protos::PublicKey| Ok(key)))? {
        TrezorResponse::Ok(key) => return Ok(Some(key)),
        TrezorResponse::Failure(failure) => {
            debug!("Device did not provide the public key: {failure:?}");
            false
        }
        // E.g. the user would need to confirm an unusual path.
        TrezorResponse::ButtonRequest(_) => true,
    };
    if confirm {
        client.call_raw(protos::Cancel::new())?;
    }
    Ok(None)
}

/// The output script that the device creates from its `key` for `script_type`. For Taproot, the
/// device only creates outputs without script leaves (BIP-86), so an output with script leaves that
/// the PSBT attributes to the device is rejected as inconsistent.
fn device_script(key: &PublicKey, script_type: OutputScriptType) -> Option<ScriptBuf> {
    let p2wpkh = || ScriptBuf::new_p2wpkh(&CompressedPublicKey(*key).wpubkey_hash());
    match script_type {
        OutputScriptType::PAYTOADDRESS => {
            Some(ScriptBuf::new_p2pkh(&bitcoin::PublicKey::new(*key).pubkey_hash()))
        }
        OutputScriptType::PAYTOWITNESS => Some(p2wpkh()),
        OutputScriptType::PAYTOP2SHWITNESS => Some(ScriptBuf::new_p2sh(&p2wpkh().script_hash())),
        OutputScriptType::PAYTOTAPROOT => {
            let secp = Secp256k1::verification_only();
            Some(ScriptBuf::new_p2tr(&secp, key.x_only_public_key().0, None))
        }
        _ => None,
    }
}

/// Answer a `TxRequest` with the data in `psbt`.
fn tx_ack(
    req: &protos::TxRequest,
    psbt: &psbt::Psbt,
    network: Network,
    change: Option<&ChangeAccount>,
) -> Result<protos::TxAck> {
    let malformed = || Error::MalformedTxRequest(req.clone());
    // Unknown request types are not mistaken for the default.
    let request_type = req.request_type.and_then(|t| t.enum_value().ok()).ok_or_else(malformed)?;
    let details = req.details.as_ref().ok_or_else(malformed)?;
    // A request for a previous transaction, otherwise for the transaction being signed.
    let prev_tx = details.has_tx_hash().then(|| prev_tx(req, psbt)).transpose()?;
    let index = || match details.has_request_index() {
        true => Ok(details.request_index() as usize),
        false => Err(malformed()),
    };
    let ack = match (request_type, prev_tx) {
        (TxRequestType::TXMETA, Some(tx)) => requests::tx_ack_meta(tx),
        (TxRequestType::TXMETA, None) => requests::tx_ack_meta(&psbt.unsigned_tx),
        (TxRequestType::TXINPUT, Some(tx)) => {
            let index = index()?;
            let input = tx.input.get(index).ok_or(Error::TxRequestInvalidIndex(index))?;
            requests::tx_ack_prev_input(input)
        }
        (TxRequestType::TXINPUT, None) => input_ack(psbt, index()?)?,
        (TxRequestType::TXOUTPUT, Some(tx)) => {
            let index = index()?;
            let output = tx.output.get(index).ok_or(Error::TxRequestInvalidIndex(index))?;
            requests::tx_ack_prev_output(output)
        }
        (TxRequestType::TXOUTPUT, None) => {
            let index = index()?;
            let output =
                psbt.unsigned_tx.output.get(index).ok_or(Error::TxRequestInvalidIndex(index))?;
            // Checked again, `psbt` may differ from the one that `change` was found for.
            let change = change.map(|account| account.change_output(psbt, index)).transpose()?;
            match change.flatten() {
                Some((path, script_type)) => {
                    requests::tx_ack_change_output(output.value, path, script_type)
                }
                None => requests::tx_ack_output(output, network)?,
            }
        }
        // Other requests are only sent for features that are not used, e.g. replacing a
        // transaction.
        _ => return Err(malformed()),
    };
    trace!("Prepared TxAck: {:?}", ack);
    Ok(ack)
}

/// The previous transaction requested by `req`, from a PSBT input that spends its output.
fn prev_tx<'a>(req: &protos::TxRequest, psbt: &'a psbt::Psbt) -> Result<&'a Transaction> {
    let txid = utils::from_rev_bytes(req.details.tx_hash())
        .ok_or_else(|| Error::MalformedTxRequest(req.clone()))?;
    let mut inputs = psbt
        .unsigned_tx
        .input
        .iter()
        .zip(&psbt.inputs)
        .filter(|(input, _)| *input.previous_output.txid.as_raw_hash() == txid)
        .peekable();
    if inputs.peek().is_none() {
        return Err(Error::TxRequestUnknownTxid(txid));
    }
    let tx = inputs
        .find_map(|(_, psbt_input)| psbt_input.non_witness_utxo.as_ref())
        .ok_or(Error::PsbtMissingInputTx(txid))?;
    if *tx.compute_txid().as_raw_hash() != txid {
        return Err(Error::InvalidPsbt(format!("previous transaction {txid} does not match")));
    }
    Ok(tx)
}

/// Input `index` of the transaction being signed, which the device signs.
fn input_ack(psbt: &psbt::Psbt, index: usize) -> Result<protos::TxAck> {
    let (input, psbt_input, spent) = input_with_utxo(psbt, index)?;
    let script = &spent.script_pubkey;
    let (script_type, _) = script_types(script, psbt_input.redeem_script.as_ref())
        .ok_or_else(|| Error::UnsupportedScript(script.clone()))?;
    let (_, path) = key_origin(script, &psbt_input.bip32_derivation, &psbt_input.tap_key_origins)
        .ok_or_else(|| Error::InvalidPsbt(format!("no key path of input {index}")))?;
    // The device signs Taproot inputs using the key path of an output without script leaves
    // (BIP-86), the signature of an input spending an output with script leaves is invalid.
    Ok(requests::tx_ack_input(input, spent.value, path, script_type))
}

/// Input `index` of the transaction being signed, its data in `psbt` and the output it spends.
fn input_with_utxo(psbt: &psbt::Psbt, index: usize) -> Result<(&TxIn, &psbt::Input, &TxOut)> {
    let input = psbt.unsigned_tx.input.get(index).ok_or(Error::TxRequestInvalidIndex(index))?;
    let psbt_input = psbt
        .inputs
        .get(index)
        .ok_or_else(|| Error::InvalidPsbt(format!("missing input {index}")))?;
    let spent = match (&psbt_input.witness_utxo, &psbt_input.non_witness_utxo) {
        (Some(utxo), _) => utxo,
        (None, Some(tx)) => tx
            .output
            .get(input.previous_output.vout as usize)
            .ok_or_else(|| Error::InvalidPsbt(format!("invalid utxo of input {index}")))?,
        (None, None) => return Err(Error::InvalidPsbt(format!("no utxo of input {index}"))),
    };
    Ok((input, psbt_input, spent))
}

/// The script types of a script with a single key, which the device creates from the key.
fn script_types(
    script: &Script,
    redeem_script: Option<&ScriptBuf>,
) -> Option<(InputScriptType, OutputScriptType)> {
    if script.is_p2pkh() {
        Some((InputScriptType::SPENDADDRESS, OutputScriptType::PAYTOADDRESS))
    } else if script.is_p2wpkh() {
        Some((InputScriptType::SPENDWITNESS, OutputScriptType::PAYTOWITNESS))
    } else if script.is_p2sh() && redeem_script.is_some_and(|s| s.is_p2wpkh()) {
        Some((InputScriptType::SPENDP2SHWITNESS, OutputScriptType::PAYTOP2SHWITNESS))
    } else if script.is_p2tr() {
        Some((InputScriptType::SPENDTAPROOT, OutputScriptType::PAYTOTAPROOT))
    } else {
        None
    }
}

/// The origin of the single key of a script, i.e. the fingerprint of the root key and the path,
/// if the PSBT knows it. For Taproot, the key of the key path, which is used by the device, the
/// PSBT may also list keys of script leaves.
fn key_origin<'a, K, T>(
    script: &Script,
    bip32_derivation: &'a BTreeMap<K, KeySource>,
    tap_key_origins: &'a BTreeMap<T, (Vec<TapLeafHash>, KeySource)>,
) -> Option<&'a KeySource> {
    if script.is_p2tr() {
        let key_path = tap_key_origins.values().filter(|(leaves, _)| leaves.is_empty());
        single(key_path.map(|(_, origin)| origin))
    } else {
        single(bip32_derivation.values())
    }
}

/// The only item of `items`, `None` if there is none or more of them.
fn single<T>(mut items: impl Iterator<Item = T>) -> Option<T> {
    match (items.next(), items.next()) {
        (Some(item), None) => Some(item),
        _ => None,
    }
}

/// Object to track the progress in the transaction signing flow.  The device will ask for various
/// parts of the transaction and dependent transactions and can at any point also ask for user
/// interaction.  The information asked for by the device is provided based on a PSBT object and the
/// resulting extra signatures are also added to the PSBT file.
///
/// It's important to always first check with the `finished()` method if more data is requested by
/// the device.  If you're not yet finished you must call the `ack_psbt()` method to send more
/// information to the device.
pub struct SignTxProgress<'a> {
    client: &'a mut Trezor,
    req: protos::TxRequest,
    change: Option<ChangeAccount>,
}

impl<'a> SignTxProgress<'a> {
    pub(crate) fn new(
        client: &mut Trezor,
        req: protos::TxRequest,
        change: Option<ChangeAccount>,
    ) -> SignTxProgress<'_> {
        SignTxProgress { client, req, change }
    }

    /// Inspector to the request message received from the device.
    pub fn tx_request(&self) -> &protos::TxRequest {
        &self.req
    }

    /// Check whether or not the signing process is finished.
    pub fn finished(&self) -> bool {
        self.req.request_type() == TxRequestType::TXFINISHED
    }

    /// Check if a signature is provided by the device.
    pub fn has_signature(&self) -> bool {
        let serialized = &self.req.serialized;
        serialized.is_some() && serialized.has_signature_index() && serialized.has_signature()
    }

    /// Get the signature provided from the device along with the input index of the signature.
    pub fn get_signature(&self) -> Option<(usize, &[u8])> {
        if self.has_signature() {
            let serialized = &self.req.serialized;
            Some((serialized.signature_index() as usize, serialized.signature()))
        } else {
            None
        }
    }

    //TODO(stevenroose) We used to have a method here `apply_signature(&mut psbt)` that would put
    // the received signature in the correct PSBT input.  However, since the signature is just a raw
    // signature instead of a scriptSig, this is harder.  It can be done, but then we'd have to have
    // the pubkey provided in the PSBT (possible thought HD path) and we'd have to do some Script
    // inspection to see if we should put it as a p2pkh sciptSig or witness data.

    /// Check if a part of the serialized signed tx is provided by the device.
    pub fn has_serialized_tx_part(&self) -> bool {
        let serialized = &self.req.serialized;
        serialized.is_some() && serialized.has_serialized_tx()
    }

    /// Get the part of the serialized signed tx from the device.
    pub fn get_serialized_tx_part(&self) -> Option<&[u8]> {
        if self.has_serialized_tx_part() {
            Some(self.req.serialized.serialized_tx())
        } else {
            None
        }
    }

    /// Manually provide a TxAck message to the device.
    ///
    /// This method will panic if `finished()` returned true,
    /// so it should always be checked in advance.
    pub fn ack_msg(
        self,
        ack: protos::TxAck,
    ) -> Result<TrezorResponse<'a, SignTxProgress<'a>, protos::TxRequest>> {
        assert!(!self.finished());
        let change = self.change;
        self.client.call(ack, Box::new(move |c, m| Ok(SignTxProgress::new(c, m, change.clone()))))
    }

    /// Provide additional PSBT information to the device.
    ///
    /// This method will panic if `apply()` returned true,
    /// so it should always be checked in advance.
    pub fn ack_psbt(
        self,
        psbt: &psbt::Psbt,
        network: Network,
    ) -> Result<TrezorResponse<'a, SignTxProgress<'a>, protos::TxRequest>> {
        assert!(!self.finished());
        let ack = tx_ack(&self.req, psbt, network, self.change.as_ref())?;
        self.ack_msg(ack)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use bitcoin::{
        absolute::LockTime, bip32::Xpriv, hashes::Hash, transaction::Version, Amount, OutPoint,
        Sequence, Txid, WPubkeyHash,
    };
    use protobuf::{EnumOrUnknown, MessageField};
    use protos::tx_request::TxRequestDetailsType;
    use std::str::FromStr;

    /// A PSBT spending output 0 of a previous transaction, with the path of its key.
    fn psbt() -> psbt::Psbt {
        let script = ScriptBuf::new_p2wpkh(&WPubkeyHash::from_byte_array([3; 20]));
        let prev_tx = Transaction {
            version: Version::ONE,
            lock_time: LockTime::from_consensus(17),
            input: vec![TxIn {
                previous_output: OutPoint { txid: Txid::from_byte_array([0x42; 32]), vout: 2 },
                script_sig: ScriptBuf::from_bytes(vec![1, 0x42]),
                sequence: Sequence(123),
                ..Default::default()
            }],
            output: vec![
                TxOut { value: Amount::from_sat(50_000), script_pubkey: script.clone() },
                TxOut { value: Amount::from_sat(60_000), script_pubkey: script.clone() },
            ],
        };
        let tx = Transaction {
            version: Version::TWO,
            lock_time: LockTime::ZERO,
            input: vec![TxIn {
                previous_output: OutPoint { txid: prev_tx.compute_txid(), vout: 0 },
                ..Default::default()
            }],
            output: vec![TxOut { value: Amount::from_sat(40_000), script_pubkey: script }],
        };
        let mut psbt = psbt::Psbt::from_unsigned_tx(tx).unwrap();
        psbt.inputs[0].non_witness_utxo = Some(prev_tx);
        let key = PublicKey::from_slice(&[2; 33]).unwrap();
        let path = DerivationPath::from_str("m/84h/0h/0h/0/0").unwrap();
        psbt.inputs[0].bip32_derivation.insert(key, (Fingerprint::default(), path));
        psbt
    }

    fn request(
        request_type: TxRequestType,
        index: Option<u32>,
        tx_hash: Option<Vec<u8>>,
    ) -> protos::TxRequest {
        let mut req = protos::TxRequest::new();
        req.set_request_type(request_type);
        req.details = MessageField::some(TxRequestDetailsType {
            request_index: index,
            tx_hash,
            ..Default::default()
        });
        req
    }

    fn prev_hash(psbt: &psbt::Psbt) -> Option<Vec<u8>> {
        let txid = psbt.unsigned_tx.input[0].previous_output.txid;
        Some(utils::to_rev_bytes(txid.as_raw_hash()).to_vec())
    }

    fn ack(req: &protos::TxRequest, psbt: &psbt::Psbt) -> Result<protos::TxAck> {
        tx_ack(req, psbt, Network::Bitcoin, None)
    }

    #[test]
    fn test_prev_tx() {
        let psbt = psbt();
        let tx = psbt.inputs[0].non_witness_utxo.as_ref().unwrap();
        let hash = prev_hash(&psbt);
        let req = request(TxRequestType::TXMETA, None, hash.clone());
        assert_eq!(ack(&req, &psbt).unwrap(), requests::tx_ack_meta(tx));
        let req = request(TxRequestType::TXINPUT, Some(0), hash.clone());
        assert_eq!(ack(&req, &psbt).unwrap(), requests::tx_ack_prev_input(&tx.input[0]));
        let req = request(TxRequestType::TXOUTPUT, Some(1), hash);
        assert_eq!(ack(&req, &psbt).unwrap(), requests::tx_ack_prev_output(&tx.output[1]));
    }

    #[test]
    fn test_prev_tx_of_other_input() {
        // Two inputs spend the previous transaction, only the second has it.
        let mut psbt = psbt();
        let tx = psbt.inputs[0].non_witness_utxo.take().unwrap();
        let outpoint = OutPoint { txid: tx.compute_txid(), vout: 1 };
        psbt.unsigned_tx.input.push(TxIn { previous_output: outpoint, ..Default::default() });
        psbt.inputs.push(psbt::Input { non_witness_utxo: Some(tx.clone()), ..Default::default() });
        let req = request(TxRequestType::TXMETA, None, prev_hash(&psbt));
        assert_eq!(ack(&req, &psbt).unwrap(), requests::tx_ack_meta(&tx));

        psbt.inputs[1].non_witness_utxo = None;
        assert!(matches!(ack(&req, &psbt), Err(Error::PsbtMissingInputTx(_))));
        // A different transaction than the one spent.
        let mut other = tx;
        other.lock_time = LockTime::ZERO;
        psbt.inputs[1].non_witness_utxo = Some(other);
        assert!(matches!(ack(&req, &psbt), Err(Error::InvalidPsbt(_))));
    }

    #[test]
    fn test_signed_tx() {
        let psbt = psbt();
        let req = request(TxRequestType::TXMETA, None, None);
        assert_eq!(ack(&req, &psbt).unwrap(), requests::tx_ack_meta(&psbt.unsigned_tx));

        let req = request(TxRequestType::TXINPUT, Some(0), None);
        let input = &ack(&req, &psbt).unwrap().tx.inputs[0];
        assert_eq!(input.amount(), 50_000);
        assert_eq!(input.script_type(), InputScriptType::SPENDWITNESS);
        assert_eq!(input.address_n.len(), 5);

        let req = request(TxRequestType::TXOUTPUT, Some(0), None);
        let output = &ack(&req, &psbt).unwrap().tx.outputs[0];
        assert!(output.has_address() && output.address_n.is_empty());
    }

    #[test]
    fn test_taproot_key_path() {
        let secp = Secp256k1::new();
        let secret_key = |b| bitcoin::secp256k1::SecretKey::from_slice(&[b; 32]).unwrap();
        let key = |b| secret_key(b).x_only_public_key(&secp).0;
        let script = ScriptBuf::new_p2tr(&secp, key(2), None);
        let path = |p| (Fingerprint::default(), DerivationPath::from_str(p).unwrap());
        let leaf = TapLeafHash::from_byte_array([7; 32]);
        let mut origins = BTreeMap::new();
        origins.insert(key(2), (vec![], path("m/86h/0h/0h/0/0")));
        origins.insert(key(3), (vec![leaf], path("m/86h/0h/1h/0/0")));
        let no_bip32 = BTreeMap::<PublicKey, KeySource>::new();
        let found = key_origin(&script, &no_bip32, &origins).unwrap();
        assert_eq!(found, &path("m/86h/0h/0h/0/0"));
        // Only a key of a script leaf.
        origins.remove(&key(2));
        assert_eq!(key_origin(&script, &no_bip32, &origins), None);
    }

    #[test]
    fn test_inputs_account() {
        let mut psbt = psbt();
        let account = DerivationPath::from_str("m/84h/0h/0h").unwrap();
        assert_eq!(inputs_account(&psbt).unwrap(), Some(account.clone()));

        // Another input spending the same previous transaction, with the same key.
        let prev_tx = psbt.inputs[0].non_witness_utxo.clone().unwrap();
        let outpoint = OutPoint { txid: prev_tx.compute_txid(), vout: 1 };
        psbt.unsigned_tx.input.push(TxIn { previous_output: outpoint, ..Default::default() });
        psbt.inputs.push(psbt::Input { non_witness_utxo: Some(prev_tx), ..Default::default() });
        let key = PublicKey::from_slice(&[2; 33]).unwrap();
        let mut set_path = |path| {
            let origin = (Fingerprint::default(), DerivationPath::from_str(path).unwrap());
            psbt.inputs[1].bip32_derivation.insert(key, origin);
            inputs_account(&psbt).unwrap()
        };
        assert_eq!(set_path("m/84h/0h/0h/1/7"), Some(account));
        assert_eq!(set_path("m/84h/0h/1h/0/0"), None);
        // Too short to have an account.
        assert_eq!(set_path("m/0/0"), None);
    }

    #[test]
    fn test_change_output() {
        let secp = Secp256k1::new();
        let master = Xpriv::new_master(Network::Bitcoin, &[7; 32]).unwrap();
        let fingerprint = master.fingerprint(&secp);
        let other_wallet = Fingerprint::from([1, 2, 3, 4]);
        let path = DerivationPath::from_str("m/84h/0h/0h").unwrap();
        let xpub = Xpub::from_priv(&secp, &master.derive_priv(&secp, &path).unwrap());
        let account = ChangeAccount { fingerprint, path, xpub };
        let key = |path: &DerivationPath| {
            CompressedPublicKey(
                Xpub::from_priv(&secp, &master.derive_priv(&secp, path).unwrap()).public_key,
            )
        };

        // Outputs paying to the key at the path in their origin, unless `key_path` is given.
        let mut psbt = psbt();
        let mut add_output = |fingerprint, path: &str, key_path: Option<&str>| {
            let path = DerivationPath::from_str(path).unwrap();
            let key = key(&key_path.map_or(path.clone(), |p| DerivationPath::from_str(p).unwrap()));
            let script_pubkey = ScriptBuf::new_p2wpkh(&key.wpubkey_hash());
            psbt.unsigned_tx.output.push(TxOut { value: Amount::from_sat(1_000), script_pubkey });
            let mut output = psbt::Output::default();
            output.bip32_derivation.insert(key.0, (fingerprint, path));
            psbt.outputs.push(output);
        };
        add_output(fingerprint, "m/84h/0h/0h/1/0", None);
        // A key of another wallet, at a path of the account.
        add_output(other_wallet, "m/84h/0h/0h/1/1", Some("m/1/2"));
        // Keys of the device in another account and at a hardened path.
        add_output(fingerprint, "m/84h/0h/1h/1/0", None);
        add_output(fingerprint, "m/84h/0h/0h/1h/0", None);

        let change: Vec<_> = (0..psbt.outputs.len())
            .map(|index| account.change_output(&psbt, index).unwrap())
            .collect();
        let path = DerivationPath::from_str("m/84h/0h/0h/1/0").unwrap();
        let expected = (&path, OutputScriptType::PAYTOWITNESS);
        assert_eq!(change, [None, Some(expected), None, None, None]);

        // Change is sent with the path of its key, other outputs with their address.
        let output_ack = |index, psbt: &psbt::Psbt| {
            let req = request(TxRequestType::TXOUTPUT, Some(index), None);
            Ok::<_, Error>(
                tx_ack(&req, psbt, Network::Bitcoin, Some(&account))?.tx.outputs[0].clone(),
            )
        };
        let output = output_ack(1, &psbt).unwrap();
        assert!(!output.has_address() && output.address_n.len() == 5);
        let output = output_ack(2, &psbt).unwrap();
        assert!(output.has_address() && output.address_n.is_empty());

        // The PSBT attributes the key of the other wallet to the device, also when it differs
        // from the PSBT that the account was found for.
        psbt.outputs[2].bip32_derivation.values_mut().for_each(|origin| origin.0 = fingerprint);
        assert!(matches!(account.change_output(&psbt, 2), Err(Error::InvalidPsbt(_))));
        assert!(matches!(output_ack(2, &psbt), Err(Error::InvalidPsbt(_))));
    }

    #[test]
    fn test_invalid_requests() {
        let psbt = psbt();
        for request_type in [TxRequestType::TXINPUT, TxRequestType::TXOUTPUT] {
            for hash in [None, prev_hash(&psbt)] {
                let req = request(request_type, Some(5), hash.clone());
                assert!(matches!(ack(&req, &psbt), Err(Error::TxRequestInvalidIndex(5))));
                let req = request(request_type, None, hash);
                assert!(matches!(ack(&req, &psbt), Err(Error::MalformedTxRequest(_))));
            }
        }
        let req = request(TxRequestType::TXMETA, None, Some(vec![]));
        assert!(matches!(ack(&req, &psbt), Err(Error::MalformedTxRequest(_))));
        let req = request(TxRequestType::TXMETA, None, Some(vec![0; 32]));
        assert!(matches!(ack(&req, &psbt), Err(Error::TxRequestUnknownTxid(_))));
        // Not used when signing a PSBT, or unknown.
        let req = request(TxRequestType::TXORIGINPUT, Some(0), None);
        assert!(matches!(ack(&req, &psbt), Err(Error::MalformedTxRequest(_))));
        let mut req = request(TxRequestType::TXMETA, None, None);
        req.request_type = Some(EnumOrUnknown::from_i32(99));
        assert!(matches!(ack(&req, &psbt), Err(Error::MalformedTxRequest(_))));
    }
}
