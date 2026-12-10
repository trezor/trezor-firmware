//! Logic to handle the sign_tx command flow.

use crate::{
    client::*,
    error::{Error, Result},
    protos::{self, tx_request::RequestType as TxRequestType, InputScriptType, OutputScriptType},
    requests, utils,
};
use bitcoin::{
    bip32::{DerivationPath, KeySource},
    psbt,
    secp256k1::{PublicKey, Secp256k1},
    CompressedPublicKey, Network, Script, ScriptBuf, TapLeafHash, Transaction, TxOut,
};
use std::collections::BTreeMap;
use tracing::{debug, trace};

/// Change outputs of the transaction being signed: their indices, the paths of their keys and
/// their script types.
pub(crate) type ChangeOutputs = BTreeMap<usize, (DerivationPath, OutputScriptType)>;

/// Find the outputs of `psbt` that the device can create itself from the path of their key, so
/// that the user does not need to confirm them.
///
/// The path in the PSBT is only trusted if the key of the device at that path results in the
/// output script. Otherwise, e.g. if the key belongs to another wallet, the device would pay to
/// its own key instead.
//
// NOTE: This might be overly cautious, or otherwise fishy. Other hosts, e.g. HWI, only compare the
// fingerprint of the key in the PSBT with `PublicKey.root_fingerprint` of the device, which needs
// a single `GetPublicKey` instead of one per change output, and works for PSBTs whose fingerprint
// is right. But a matching fingerprint does not prove that the key in the PSBT is the key of the
// device at that path. If it is not, e.g. due to a bug or a malicious coordinator, the device
// pays the change to its own address at that path, which the wallet may not track (e.g. beyond
// its gap limit), and change is not shown to the user.
pub(crate) fn change_outputs(
    client: &mut Trezor,
    psbt: &psbt::Psbt,
    network: Network,
) -> Result<ChangeOutputs> {
    let mut change = ChangeOutputs::new();
    let outputs = psbt.unsigned_tx.output.iter().zip(&psbt.outputs).enumerate();
    for (index, (output, psbt_output)) in outputs {
        let script = &output.script_pubkey;
        let Some(path) =
            key_path(script, &psbt_output.bip32_derivation, &psbt_output.tap_key_origins)
        else {
            continue;
        };
        let Some((_, script_type)) = script_types(script, psbt_output.redeem_script.as_ref())
        else {
            continue;
        };
        let Some(key) = device_key(client, path, network)? else {
            continue;
        };
        if device_script(&key, script_type).as_ref() == Some(script) {
            change.insert(index, (path.clone(), script_type));
        } else {
            debug!("Output {index} does not pay to the key of the device at {path}.");
        }
    }
    Ok(change)
}

/// The public key of the device at `path`, `None` if the device does not provide it.
fn device_key(
    client: &mut Trezor,
    path: &DerivationPath,
    network: Network,
) -> Result<Option<PublicKey>> {
    let confirm = match client.get_public_key(path, network, false)? {
        TrezorResponse::Ok(xpub) => return Ok(Some(xpub.public_key)),
        TrezorResponse::Failure(_) => false,
        // E.g. the user would need to confirm an unusual path.
        TrezorResponse::ButtonRequest(_) => true,
    };
    if confirm {
        client.call_raw(protos::Cancel::new())?;
    }
    Ok(None)
}

/// The output script that the device creates from its `key` for `script_type`.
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
    change: &ChangeOutputs,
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
            match change.get(&index) {
                Some((path, script_type)) => {
                    requests::tx_ack_change_output(output.value, path, *script_type)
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
    let input = psbt.unsigned_tx.input.get(index).ok_or(Error::TxRequestInvalidIndex(index))?;
    let psbt_input = psbt
        .inputs
        .get(index)
        .ok_or_else(|| Error::InvalidPsbt(format!("missing input {index}")))?;
    let spent: &TxOut = match (&psbt_input.witness_utxo, &psbt_input.non_witness_utxo) {
        (Some(utxo), _) => utxo,
        (None, Some(tx)) => tx
            .output
            .get(input.previous_output.vout as usize)
            .ok_or_else(|| Error::InvalidPsbt(format!("invalid utxo of input {index}")))?,
        (None, None) => return Err(Error::InvalidPsbt(format!("no utxo of input {index}"))),
    };
    let script = &spent.script_pubkey;
    let (script_type, _) = script_types(script, psbt_input.redeem_script.as_ref())
        .ok_or_else(|| Error::UnsupportedScript(script.clone()))?;
    let path = key_path(script, &psbt_input.bip32_derivation, &psbt_input.tap_key_origins)
        .ok_or_else(|| Error::InvalidPsbt(format!("no key path of input {index}")))?;
    Ok(requests::tx_ack_input(input, spent.value, path, script_type))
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

/// The path of the single key of a script, if the PSBT knows it. For Taproot, the key of the
/// key path, which is used by the device, the PSBT may also list keys of script leaves.
fn key_path<'a, K, T>(
    script: &Script,
    bip32_derivation: &'a BTreeMap<K, KeySource>,
    tap_key_origins: &'a BTreeMap<T, (Vec<TapLeafHash>, KeySource)>,
) -> Option<&'a DerivationPath> {
    if script.is_p2tr() {
        let key_path = tap_key_origins.values().filter(|(leaves, _)| leaves.is_empty());
        single(key_path.map(|(_, (_, path))| path))
    } else {
        single(bip32_derivation.values().map(|(_, path)| path))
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
    change: ChangeOutputs,
}

impl<'a> SignTxProgress<'a> {
    pub(crate) fn new(
        client: &mut Trezor,
        req: protos::TxRequest,
        change: ChangeOutputs,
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
        let ack = tx_ack(&self.req, psbt, network, &self.change)?;
        self.ack_msg(ack)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use bitcoin::{
        absolute::LockTime, bip32::Fingerprint, hashes::Hash, transaction::Version, Amount,
        OutPoint, Sequence, TxIn, Txid, WPubkeyHash,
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
        tx_ack(req, psbt, Network::Bitcoin, &ChangeOutputs::new())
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
        // Only outputs verified to pay to the device are change.
        let path = DerivationPath::from_str("m/84h/0h/0h/1/0").unwrap();
        let change = ChangeOutputs::from([(0, (path, OutputScriptType::PAYTOWITNESS))]);
        let ack = tx_ack(&req, &psbt, Network::Bitcoin, &change).unwrap();
        assert!(!ack.tx.outputs[0].has_address() && ack.tx.outputs[0].address_n.len() == 5);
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
        let found = key_path(&script, &no_bip32, &origins).unwrap();
        assert_eq!(found, &DerivationPath::from_str("m/86h/0h/0h/0/0").unwrap());
        // Only a key of a script leaf.
        origins.remove(&key(2));
        assert_eq!(key_path(&script, &no_bip32, &origins), None);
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
