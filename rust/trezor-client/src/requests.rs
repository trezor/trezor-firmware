//! Builders of requests sent to the device, without doing any I/O.
//!
//! The client builds its requests using these functions. Applications that handle the
//! communication with the device themselves can encode the requests using
//! [`crate::protocol::v1`] and parse the responses using [`crate::responses`]. Requests without
//! parameters, e.g. `Initialize` or `ButtonAck`, are created using `new()` of the message type in
//! [`crate::protos`].

use crate::{
    error::{Error, Result},
    protos::{self, features::Capability},
};
use unicode_normalization::UnicodeNormalization;

/// The wallet to open in a new session.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Passphrase {
    /// The standard wallet, i.e. an empty passphrase.
    Standard,
    /// The passphrase is entered by the user on the device. Not supported by the Trezor One.
    OnDevice,
    /// [`Passphrase::OnDevice`] if passphrase protection is enabled and the device supports
    /// entering the passphrase, otherwise [`Passphrase::Standard`].
    Auto,
    /// The passphrase is provided by the host. [`Passphrase::resolve`] normalizes it to Unicode
    /// NFKD as BIP-39 specifies, so that the same text opens the same wallet however it was
    /// entered, like other Trezor clients do.
    Host(String),
}

impl Passphrase {
    /// Resolve [`Passphrase::Auto`] and an empty passphrase, normalize a passphrase provided by
    /// the host, and check that the wallet can be opened with the passphrase settings of the
    /// device in `features`, including the maximum length of the normalized passphrase.
    pub fn resolve(self, features: &protos::Features) -> Result<Self> {
        let protection = features.passphrase_protection();
        let entry = Capability::Capability_PassphraseEntry;
        let on_device = features.capabilities.iter().any(|c| *c == entry.into());
        let passphrase = match self {
            Passphrase::Auto if protection && on_device => Passphrase::OnDevice,
            Passphrase::Auto => Passphrase::Standard,
            Passphrase::Host(passphrase) if passphrase.is_empty() => Passphrase::Standard,
            Passphrase::Host(passphrase) => Passphrase::Host(passphrase.nfkd().collect()),
            passphrase => passphrase,
        };
        if passphrase != Passphrase::Standard && !protection {
            return Err(Error::Passphrase("passphrase protection is disabled"));
        }
        if passphrase == Passphrase::OnDevice && !on_device {
            return Err(Error::Passphrase("the device does not support passphrase entry"));
        }
        // The device asks for the passphrase itself and opens the wallet the user enters.
        if protection &&
            features.passphrase_always_on_device() &&
            passphrase != Passphrase::OnDevice
        {
            return Err(Error::Passphrase("passphrase must be entered on the device"));
        }
        // Devices that do not report the maximum length accept 50 bytes, the default.
        if let Passphrase::Host(passphrase) = &passphrase {
            if passphrase.len() > features.max_passphrase_len() as usize {
                return Err(Error::Passphrase("the passphrase is too long"));
            }
        }
        Ok(passphrase)
    }
}

/// The different options for the number of words in a seed phrase.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum WordCount {
    W12 = 12,
    W18 = 18,
    W24 = 24,
}

/// Answer to a `PinMatrixRequest` of the Trezor One. The PIN is encoded using the scrambled
/// matrix shown on the device: each digit is replaced by its position in the matrix, numbered
/// like a numeric keypad (7 8 9 in the top row).
pub fn pin_matrix_ack(pin: String) -> protos::PinMatrixAck {
    let mut ack = protos::PinMatrixAck::new();
    ack.set_pin(pin);
    ack
}

/// Answer to a `PassphraseRequest`, opening the wallet for `passphrase`, which should be resolved
/// first, see [`Passphrase::resolve`]. [`Passphrase::Auto`] opens the standard wallet.
pub fn passphrase_ack(passphrase: &Passphrase) -> protos::PassphraseAck {
    let mut ack = protos::PassphraseAck::new();
    match passphrase {
        Passphrase::Host(passphrase) => ack.set_passphrase(passphrase.clone()),
        Passphrase::OnDevice => ack.set_on_device(true),
        Passphrase::Standard | Passphrase::Auto => ack.set_passphrase(String::new()),
    }
    ack
}

/// Get the public key of `m/0'`, whose parent is the root key of the wallet. The device responds
/// with `PublicKey`, see [`crate::responses::root_fingerprint`]. Like
/// `GET_ROOT_FINGERPRINT_MESSAGE` in trezorlib, `PublicKey.root_fingerprint` is missing in older
/// firmware.
pub fn get_root_fingerprint() -> protos::GetPublicKey {
    let mut req = protos::GetPublicKey::new();
    req.address_n = vec![0x8000_0000];
    req.set_show_display(false);
    req.set_ignore_xpub_magic(true);
    req.set_ecdsa_curve_name("secp256k1".to_owned());
    req
}

/// Answer to an `EntropyRequest` while creating a new wallet. The entropy must be 32 bytes long.
pub fn entropy_ack(entropy: Vec<u8>) -> Result<protos::EntropyAck> {
    if entropy.len() != 32 {
        return Err(Error::InvalidEntropy);
    }
    let mut ack = protos::EntropyAck::new();
    ack.set_entropy(entropy);
    Ok(ack)
}

/// Create a new wallet. The device then asks for entropy, see [`entropy_ack`].
pub fn reset_device(
    strength: u32,
    passphrase_protection: bool,
    pin_protection: bool,
    label: String,
    skip_backup: bool,
    no_backup: bool,
) -> protos::ResetDevice {
    let mut req = protos::ResetDevice::new();
    req.set_strength(strength);
    req.set_passphrase_protection(passphrase_protection);
    req.set_pin_protection(pin_protection);
    req.set_label(label);
    req.set_skip_backup(skip_backup);
    req.set_no_backup(no_backup);
    req
}

/// Recover a wallet from an English seed phrase, which the user enters using scrambled words.
/// With `dry_run`, only check the seed phrase against the wallet on the device.
pub fn recover_device(
    word_count: WordCount,
    passphrase_protection: bool,
    pin_protection: bool,
    label: String,
    dry_run: bool,
) -> protos::RecoveryDevice {
    let mut req = protos::RecoveryDevice::new();
    req.set_word_count(word_count as u32);
    req.set_passphrase_protection(passphrase_protection);
    req.set_pin_protection(pin_protection);
    req.set_label(label);
    req.set_enforce_wordlist(true);
    if dry_run {
        req.set_type(protos::RecoveryType::DryRun);
    } else {
        req.set_type(protos::RecoveryType::NormalRecovery);
    }
    req.set_input_method(protos::recovery_device::RecoveryDeviceInputMethod::ScrambledWords);
    //TODO(stevenroose) support languages
    req.set_language("english".to_owned());
    req
}

/// Change the settings of the device, settings that are `None` are not changed.
pub fn apply_settings(
    label: Option<String>,
    use_passphrase: Option<bool>,
    homescreen: Option<Vec<u8>>,
    auto_lock_delay_ms: Option<u32>,
) -> protos::ApplySettings {
    let mut req = protos::ApplySettings::new();
    if let Some(label) = label {
        req.set_label(label);
    }
    if let Some(use_passphrase) = use_passphrase {
        req.set_use_passphrase(use_passphrase);
    }
    if let Some(homescreen) = homescreen {
        req.set_homescreen(homescreen);
    }
    if let Some(auto_lock_delay_ms) = auto_lock_delay_ms {
        req.set_auto_lock_delay_ms(auto_lock_delay_ms);
    }
    req
}

#[cfg(feature = "bitcoin")]
pub use self::bitcoin::*;

#[cfg(feature = "bitcoin")]
mod bitcoin {
    use crate::{
        error::{Error, Result},
        protos::{
            self,
            tx_ack::{
                transaction_type::{TxInputType, TxOutputBinType, TxOutputType},
                TransactionType,
            },
            InputScriptType, OutputScriptType,
        },
        utils,
    };
    use bitcoin::{
        bip32::DerivationPath, script::Instruction, Amount, Network, ScriptBuf, Transaction, TxIn,
        TxOut,
    };

    /// Get the extended public key at `path`. The device responds with `PublicKey`, see
    /// [`crate::responses::public_key`].
    pub fn get_public_key(
        path: &DerivationPath,
        network: Network,
        show_display: bool,
    ) -> protos::GetPublicKey {
        let mut req = protos::GetPublicKey::new();
        req.address_n = utils::convert_path(path);
        req.set_show_display(show_display);
        req.set_coin_name(utils::coin_name(network).to_owned());
        req
    }

    /// Get the address at `path`, showing it on the device if `show_display` is set. The device
    /// responds with `Address`, see [`crate::responses::address`].
    pub fn get_address(
        path: &DerivationPath,
        script_type: InputScriptType,
        network: Network,
        show_display: bool,
    ) -> protos::GetAddress {
        let mut req = protos::GetAddress::new();
        req.address_n = utils::convert_path(path);
        req.set_coin_name(utils::coin_name(network).to_owned());
        req.set_show_display(show_display);
        req.set_script_type(script_type);
        req
    }

    /// Start signing `tx`. The device then requests the details of the transaction using
    /// `TxRequest` messages.
    pub fn sign_tx(tx: &Transaction, network: Network) -> protos::SignTx {
        let mut req = protos::SignTx::new();
        req.set_inputs_count(tx.input.len() as u32);
        req.set_outputs_count(tx.output.len() as u32);
        req.set_coin_name(utils::coin_name(network).to_owned());
        req.set_version(tx.version.0 as u32);
        req.set_lock_time(tx.lock_time.to_consensus_u32());
        req
    }

    /// Sign `message` with the key at `path`. The device responds with `MessageSignature`, see
    /// [`crate::responses::message_signature`].
    ///
    /// The bytes are signed as they are. Text should be normalized to Unicode NFC first, as the
    /// client does, see [`utils::nfc_normalize`].
    pub fn sign_message(
        message: &[u8],
        path: &DerivationPath,
        script_type: InputScriptType,
        network: Network,
    ) -> protos::SignMessage {
        let mut req = protos::SignMessage::new();
        req.address_n = utils::convert_path(path);
        req.set_message(message.to_vec());
        req.set_coin_name(utils::coin_name(network).to_owned());
        req.set_script_type(script_type);
        req
    }

    /// Answer to a `TxRequest` for the metadata of `tx`, which is either the transaction being
    /// signed or a previous transaction whose output it spends.
    pub fn tx_ack_meta(tx: &Transaction) -> protos::TxAck {
        let mut meta = TransactionType::new();
        meta.set_version(tx.version.0 as u32);
        meta.set_lock_time(tx.lock_time.to_consensus_u32());
        meta.set_inputs_cnt(tx.input.len() as u32);
        meta.set_outputs_cnt(tx.output.len() as u32);
        tx_ack(meta)
    }

    /// Answer to a `TxRequest` for an input of a previous transaction.
    pub fn tx_ack_prev_input(input: &TxIn) -> protos::TxAck {
        let mut tx = TransactionType::new();
        tx.inputs.push(tx_input(input));
        tx_ack(tx)
    }

    /// Answer to a `TxRequest` for an output of a previous transaction.
    pub fn tx_ack_prev_output(output: &TxOut) -> protos::TxAck {
        let mut bin_output = TxOutputBinType::new();
        bin_output.set_amount(output.value.to_sat());
        bin_output.set_script_pubkey(output.script_pubkey.to_bytes());
        let mut tx = TransactionType::new();
        tx.bin_outputs.push(bin_output);
        tx_ack(tx)
    }

    /// Answer to a `TxRequest` for an input of the transaction being signed. The input spends an
    /// output of `amount`, the device signs it with the key at `path` for `script_type`.
    pub fn tx_ack_input(
        input: &TxIn,
        amount: Amount,
        path: &DerivationPath,
        script_type: InputScriptType,
    ) -> protos::TxAck {
        let mut tx_input = tx_input(input);
        tx_input.address_n = utils::convert_path(path);
        tx_input.set_script_type(script_type);
        tx_input.set_amount(amount.to_sat());
        let mut tx = TransactionType::new();
        tx.inputs.push(tx_input);
        tx_ack(tx)
    }

    /// Answer to a `TxRequest` for an output of the transaction being signed, which pays to an
    /// address or is an `OP_RETURN` output with a single push of data. The user confirms it on
    /// the device.
    pub fn tx_ack_output(output: &TxOut, network: Network) -> Result<protos::TxAck> {
        let script = &output.script_pubkey;
        let mut tx_output = TxOutputType::new();
        tx_output.set_amount(output.value.to_sat());
        if script.is_op_return() {
            // The device creates the script from the data, which must result in the same script.
            let data = match script.instructions().nth(1) {
                Some(Ok(Instruction::PushBytes(data))) => data,
                _ => return Err(Error::UnsupportedScript(script.clone())),
            };
            if ScriptBuf::new_op_return(data) != *script {
                return Err(Error::UnsupportedScript(script.clone()));
            }
            tx_output.set_script_type(OutputScriptType::PAYTOOPRETURN);
            tx_output.set_op_return_data(data.as_bytes().to_vec());
        } else {
            let address = utils::address_from_script(script, network)
                .ok_or_else(|| Error::UnsupportedScript(script.clone()))?;
            tx_output.set_script_type(OutputScriptType::PAYTOADDRESS);
            tx_output.set_address(address.to_string());
        }
        let mut tx = TransactionType::new();
        tx.outputs.push(tx_output);
        Ok(tx_ack(tx))
    }

    /// Answer to a `TxRequest` for a change output of the transaction being signed, paying
    /// `amount` to the key at `path`. The device creates the output script for `script_type`, so
    /// that the user does not need to confirm the output.
    pub fn tx_ack_change_output(
        amount: Amount,
        path: &DerivationPath,
        script_type: OutputScriptType,
    ) -> protos::TxAck {
        let mut tx_output = TxOutputType::new();
        tx_output.set_amount(amount.to_sat());
        tx_output.address_n = utils::convert_path(path);
        tx_output.set_script_type(script_type);
        let mut tx = TransactionType::new();
        tx.outputs.push(tx_output);
        tx_ack(tx)
    }

    fn tx_input(input: &TxIn) -> TxInputType {
        let mut tx_input = TxInputType::new();
        let prev_hash = utils::to_rev_bytes(input.previous_output.txid.as_raw_hash());
        tx_input.set_prev_hash(prev_hash.to_vec());
        tx_input.set_prev_index(input.previous_output.vout);
        tx_input.set_script_sig(input.script_sig.to_bytes());
        tx_input.set_sequence(input.sequence.to_consensus_u32());
        tx_input
    }

    fn tx_ack(tx: TransactionType) -> protos::TxAck {
        let mut ack = protos::TxAck::new();
        ack.tx = protobuf::MessageField::some(tx);
        ack
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn features(protection: bool, on_device: bool, always_on_device: bool) -> protos::Features {
        let mut features = protos::Features::new();
        features.set_passphrase_protection(protection);
        if on_device {
            features.capabilities.push(Capability::Capability_PassphraseEntry.into());
        }
        features.set_passphrase_always_on_device(always_on_device);
        features
    }

    #[test]
    fn test_passphrase_resolve() {
        let host = || Passphrase::Host("secret".to_owned());
        let unprotected = features(false, true, false);
        assert_eq!(Passphrase::Auto.resolve(&unprotected).unwrap(), Passphrase::Standard);
        assert_eq!(
            Passphrase::Host(String::new()).resolve(&unprotected).unwrap(),
            Passphrase::Standard
        );
        assert!(matches!(host().resolve(&unprotected), Err(Error::Passphrase(_))));

        let protected = features(true, true, false);
        assert_eq!(Passphrase::Auto.resolve(&protected).unwrap(), Passphrase::OnDevice);
        assert_eq!(host().resolve(&protected).unwrap(), host());
        // "é" as a single character, decomposed into "e" with a combining accent.
        let composed = Passphrase::Host("caf\u{e9}".to_owned()).resolve(&protected).unwrap();
        assert_eq!(composed, Passphrase::Host("cafe\u{301}".to_owned()));

        // The normalized passphrase is limited to 50 bytes, unless the device reports otherwise.
        let resolve = |passphrase: String, features| Passphrase::Host(passphrase).resolve(features);
        assert!(resolve("a".repeat(50), &protected).is_ok());
        assert!(matches!(resolve("a".repeat(51), &protected), Err(Error::Passphrase(_))));
        // Each "é" is two bytes, three bytes when normalized.
        assert!(matches!(resolve("\u{e9}".repeat(25), &protected), Err(Error::Passphrase(_))));
        let mut longer = protected.clone();
        longer.set_max_passphrase_len(128);
        assert!(resolve("\u{e9}".repeat(42), &longer).is_ok());
        assert!(matches!(resolve("\u{e9}".repeat(43), &longer), Err(Error::Passphrase(_))));

        // Trezor One.
        let no_entry = features(true, false, false);
        assert_eq!(Passphrase::Auto.resolve(&no_entry).unwrap(), Passphrase::Standard);
        assert!(matches!(Passphrase::OnDevice.resolve(&no_entry), Err(Error::Passphrase(_))));

        let always_on_device = features(true, true, true);
        assert!(matches!(host().resolve(&always_on_device), Err(Error::Passphrase(_))));
        let standard = Passphrase::Standard.resolve(&always_on_device);
        assert!(matches!(standard, Err(Error::Passphrase(_))));
        assert_eq!(Passphrase::Auto.resolve(&always_on_device).unwrap(), Passphrase::OnDevice);
    }

    #[test]
    fn test_acks() {
        assert_eq!(pin_matrix_ack("7319".to_owned()).pin(), "7319");
        let ack = passphrase_ack(&Passphrase::Host("secret".to_owned()));
        assert_eq!((ack.passphrase(), ack.has_on_device()), ("secret", false));
        let ack = passphrase_ack(&Passphrase::Standard);
        assert_eq!((ack.has_passphrase(), ack.passphrase()), (true, ""));
        let ack = passphrase_ack(&Passphrase::OnDevice);
        assert_eq!((ack.has_passphrase(), ack.on_device()), (false, true));
        assert_eq!(entropy_ack(vec![7; 32]).unwrap().entropy(), [7; 32]);
        for len in [0, 31, 33] {
            assert!(matches!(entropy_ack(vec![0; len]), Err(Error::InvalidEntropy)));
        }
    }

    #[test]
    fn test_management() {
        let req = recover_device(WordCount::W24, true, false, "label".to_owned(), true);
        assert_eq!(req.word_count(), 24);
        assert_eq!(req.type_(), protos::RecoveryType::DryRun);
        assert!(req.enforce_wordlist());
        // Unset settings are not changed.
        assert_eq!(apply_settings(None, None, None, None), protos::ApplySettings::new());
        let req = apply_settings(None, Some(false), None, Some(0));
        assert_eq!((req.has_use_passphrase(), req.use_passphrase()), (true, false));
        assert_eq!((req.has_auto_lock_delay_ms(), req.auto_lock_delay_ms()), (true, 0));
    }

    #[cfg(feature = "bitcoin")]
    #[test]
    fn test_bitcoin() {
        use ::bitcoin::{bip32::DerivationPath, Network};
        use std::str::FromStr;

        let path = DerivationPath::from_str("m/84h/1h/0h/0/5").unwrap();
        let req = get_address(&path, protos::InputScriptType::SPENDWITNESS, Network::Signet, true);
        assert_eq!(req.address_n, [84 | 1 << 31, 1 | 1 << 31, 1 << 31, 0, 5]);
        assert_eq!(req.coin_name(), "Signet");
        assert!(req.show_display());
        // Not normalized, not even text.
        let message = b"e\xcc\x81\xff";
        let req =
            sign_message(message, &path, protos::InputScriptType::SPENDWITNESS, Network::Bitcoin);
        assert_eq!(req.message(), message);
        assert_eq!(req.coin_name(), "Bitcoin");
    }

    #[cfg(feature = "bitcoin")]
    #[test]
    fn test_tx_acks() {
        use ::bitcoin::{
            bip32::DerivationPath, script::PushBytes, Address, Amount, Network, ScriptBuf, TxOut,
        };
        use protos::OutputScriptType;
        use std::str::FromStr;

        let output = |value, script_pubkey| TxOut { value: Amount::from_sat(value), script_pubkey };
        let address = Address::from_str("mvbu1Gdy8SUjTenqerxUaZyYjmveZvt33q").unwrap();
        let payment = output(1000, address.assume_checked().script_pubkey());
        let ack = tx_ack_output(&payment, Network::Testnet).unwrap();
        let tx_output = &ack.tx.outputs[0];
        assert_eq!(tx_output.address(), "mvbu1Gdy8SUjTenqerxUaZyYjmveZvt33q");
        assert_eq!(tx_output.amount(), 1000);
        assert_eq!(tx_output.script_type(), OutputScriptType::PAYTOADDRESS);

        let data = <&PushBytes>::try_from(b"hello".as_slice()).unwrap();
        let ack = tx_ack_output(&output(0, ScriptBuf::new_op_return(data)), Network::Testnet);
        let tx_output = &ack.unwrap().tx.outputs[0];
        assert_eq!(tx_output.script_type(), OutputScriptType::PAYTOOPRETURN);
        assert_eq!(tx_output.op_return_data(), b"hello");
        assert!(!tx_output.has_address());

        // The device would create a different script: a non-minimal push, two pushes, or no
        // address.
        for script in [&b"\x6a\x4c\x02hi"[..], b"\x6a\x01h\x01i", b"\x51"] {
            let ack =
                tx_ack_output(&output(0, ScriptBuf::from_bytes(script.to_vec())), Network::Testnet);
            assert!(matches!(ack, Err(Error::UnsupportedScript(_))));
        }

        let path = DerivationPath::from_str("m/84h/1h/0h/1/0").unwrap();
        let ack = tx_ack_change_output(Amount::from_sat(5), &path, OutputScriptType::PAYTOWITNESS);
        let tx_output = &ack.tx.outputs[0];
        assert_eq!(tx_output.address_n, [84 | 1 << 31, 1 | 1 << 31, 1 << 31, 1, 0]);
        assert_eq!(tx_output.script_type(), OutputScriptType::PAYTOWITNESS);
        assert!(!tx_output.has_address());
    }
}
