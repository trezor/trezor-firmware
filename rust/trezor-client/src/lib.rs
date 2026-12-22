//! # Trezor API library
//!
//! ## Features
//!
//! - `client` (default): blocking client communicating with the devices, see below.
//! - `webusb` (default): connecting to devices over USB, requires libusb.
//! - `bitcoin`, `ethereum` and `solana` (default): protobuf messages and client implementations for
//!   the coins. Other coins, e.g. `cardano`, only have protobuf messages.
//!
//! Without `client`, the crate provides the protobuf messages ([`protos`] and
//! [`TrezorMessage`]), the protocol v1 codec ([`protocol::v1`]), builders of requests
//! ([`requests`]) and parsers of responses ([`responses`]), e.g. for applications that handle
//! the communication with the device themselves.
#![cfg_attr(
    feature = "client",
    doc = r#"
## Connecting

Use the public top-level methods `find_devices()` and `unique()` to find devices.  When using
`find_devices()`, a list of different available devices is returned.  To connect to one or more
of them, use their `connect()` method. Connecting requires a [`Config`] with the name of the
application. [`find_devices_by_path()`] selects devices by their path, e.g. `udp:127.0.0.1:21324`
for the emulator.

The DebugLink of the emulator or of a device with debug firmware is available using
[`AvailableDevice::connect_debuglink`] or [`Trezor::debuglink`].

Operations that need the seed require a session, see [`Trezor::new_session`].

## Logging

We use the [`tracing`] crate, so any subscriber that supports it can be attached.
Please be aware that `trace` logging can contain sensitive data.
"#
)]
#![warn(unreachable_pub, rustdoc::all)]
#![cfg_attr(not(test), warn(unused_crate_dependencies))]
#![deny(unused_must_use, rust_2018_idioms)]
#![cfg_attr(docsrs, feature(doc_cfg))]

#[cfg(feature = "client")]
mod config;
#[cfg(feature = "client")]
mod device;
mod messages;

#[cfg(feature = "client")]
pub mod client;
pub mod error;
pub mod protocol;
pub mod protos;
pub mod requests;
pub mod responses;
#[cfg(feature = "client")]
pub mod thp;
#[cfg(feature = "client")]
pub mod transport;
#[cfg(feature = "bitcoin")]
pub mod utils;

#[cfg(all(feature = "client", feature = "bitcoin"))]
mod flows {
    pub(crate) mod sign_tx;
}

#[cfg(feature = "client")]
pub use client::{ButtonRequestType, CodeEntryPairing, Features, PinMatrixRequestType, Trezor};
#[cfg(feature = "client")]
pub use config::Config;
#[cfg(feature = "client")]
pub use device::{find_devices, find_devices_by_path, unique, AvailableDevice};
#[cfg(feature = "client")]
pub use error::ThpError;
pub use error::{Error, Result};
pub use messages::TrezorMessage;
#[cfg(feature = "client")]
pub use protocol::ProtocolVersion;
pub use requests::{Passphrase, WordCount};
#[cfg(feature = "client")]
pub use thp::PairingCredential;

#[cfg(feature = "bitcoin")]
pub use protos::InputScriptType;

// The emulator tests use the default features.
#[cfg(all(test, feature = "client", feature = "bitcoin", feature = "ethereum"))]
mod tests {
    use std::{
        str::FromStr,
        sync::{
            atomic::{AtomicBool, AtomicUsize, Ordering},
            Arc, Mutex,
        },
        thread,
        time::{Duration, Instant},
    };

    use bitcoin::{bip32::DerivationPath, hex::FromHex};
    use serial_test::serial;

    use crate::protos::{
        debug_link_decision::DebugButton, debug_link_get_state::DebugWaitType, DebugLinkDecision,
        DebugLinkGetPairingInfo, DebugLinkGetState, DebugLinkPairingInfo, DebugLinkState,
        IdentityType,
    };

    use super::{requests::h_, *};

    fn test_config() -> Config {
        Config::new("trezor-client tests")
    }

    /// Devices selected by `TREZOR_PATH`, so that the tests can use an emulator on any port.
    fn find_test_devices() -> Vec<AvailableDevice> {
        find_devices_by_path(std::env::var("TREZOR_PATH").ok().as_deref())
    }

    fn find_emulator() -> AvailableDevice {
        find_test_devices().into_iter().find(|t| t.is_emulator()).expect("No emulator found")
    }

    fn connect_emulator(config: &Config) -> Trezor {
        find_emulator().connect(config).expect("Failed to connect to emulator")
    }

    fn connect_debuglink() -> Trezor {
        find_emulator().connect_debuglink().expect("Failed to connect to DebugLink")
    }

    /// Confirm on the emulator using the DebugLink whenever the user needs to, i.e. when the
    /// emulator sends a button request. Returns the number of confirmations so far.
    fn confirm_with_debuglink(emulator: &mut Trezor) -> Arc<AtomicUsize> {
        let debuglink = Mutex::new(connect_debuglink());
        let confirmations = Arc::new(AtomicUsize::new(0));
        let counter = confirmations.clone();
        emulator.set_button_callback(move |_| {
            let mut decision = DebugLinkDecision::new();
            decision.set_button(DebugButton::YES);
            debuglink.lock().unwrap().send_message(decision).expect("Failed to confirm");
            counter.fetch_add(1, Ordering::Relaxed);
        });
        confirmations
    }

    /// Connect to the emulator, pairing if needed. Confirmations on the device are done using
    /// the DebugLink, see [`confirm_with_debuglink`].
    fn connect_paired() -> Trezor {
        let mut emulator = connect_emulator(&test_config());
        confirm_with_debuglink(&mut emulator);
        if emulator.needs_pairing() {
            emulator.pair_skip().expect("Failed to pair");
        }
        emulator
    }

    fn init_emulator() -> Trezor {
        let mut emulator = connect_paired();
        emulator.new_session(Passphrase::Standard).expect("Failed to open the wallet");
        emulator
    }

    #[test]
    #[serial]
    fn test_emulator_find() {
        let trezors = find_test_devices();
        assert!(!trezors.is_empty());
        assert!(trezors.iter().any(|t| t.is_emulator()));
    }

    #[test]
    #[serial]
    fn test_debuglink() {
        let emulator = connect_paired();
        let mut debuglink = emulator.debuglink().expect("Failed to connect to DebugLink");
        let state: DebugLinkState =
            debuglink.call(DebugLinkGetState::new()).expect("Failed to read state");
        // The SLIP-14 seed, also the Trezor One shows no layout tokens.
        assert_eq!(state.mnemonic_secret(), ["all"; 12].join(" ").as_bytes());
    }

    #[test]
    #[serial]
    fn test_emulator_features() {
        let mut emulator = init_emulator();
        let features = emulator.features().expect("Failed to get features");
        assert_eq!(features.vendor(), "trezor.io");
        assert!(features.initialized());
        assert!(!features.firmware_present());
        assert!(features.initialized());
        assert!(!features.pin_protection());
        assert!(!features.passphrase_protection());
        assert!(["1", "T", "Safe 3", "Safe 5", "Safe 7"].contains(&features.model()));
    }

    /// Thread started by [`confirm_next_dialog`]. If dropped before [`DialogConfirmer::join`],
    /// e.g. because the test failed, it stops the thread, which would otherwise confirm a dialog
    /// of the next test.
    struct DialogConfirmer {
        stop: Arc<AtomicBool>,
        thread: Option<thread::JoinHandle<()>>,
    }

    impl DialogConfirmer {
        /// Wait until the dialog is confirmed.
        fn join(mut self) {
            self.thread.take().unwrap().join().unwrap();
        }
    }

    impl Drop for DialogConfirmer {
        fn drop(&mut self) {
            self.stop.store(true, Ordering::Relaxed);
            if let Some(thread) = self.thread.take() {
                let _ = thread.join();
            }
        }
    }

    /// Layout currently shown by the emulator.
    fn read_layout(debuglink: &mut Trezor) -> String {
        let mut req = DebugLinkGetState::new();
        req.set_wait_layout(DebugWaitType::CURRENT_LAYOUT);
        let state: DebugLinkState = debuglink.call(req).expect("Failed to read layout");
        state.tokens.concat()
    }

    /// Spawn a thread that confirms the first dialog shown after this call, i.e. a layout
    /// different from the current one that is not the homescreen. Call it before the request
    /// that shows the dialog.
    ///
    /// Unlike [`confirm_with_debuglink`], this doesn't confirm any further screens, e.g. the
    /// pairing code screen, which would cancel pairing when confirmed.
    fn confirm_next_dialog() -> DialogConfirmer {
        confirm_dialog(true)
    }

    /// Spawn a thread that confirms the dialog shown now, or the next one if none is shown.
    fn confirm_current_dialog() -> DialogConfirmer {
        confirm_dialog(false)
    }

    fn confirm_dialog(next: bool) -> DialogConfirmer {
        let mut debuglink = connect_debuglink();
        // Read before returning, i.e. before the dialog can appear.
        let initial = next.then(|| read_layout(&mut debuglink));
        let stop = Arc::new(AtomicBool::new(false));
        let stop_thread = stop.clone();
        let thread = thread::spawn(move || {
            let deadline = Instant::now() + Duration::from_secs(30);
            loop {
                if stop_thread.load(Ordering::Relaxed) {
                    return;
                }
                assert!(Instant::now() < deadline, "No dialog appeared");
                let layout = read_layout(&mut debuglink);
                if !layout.is_empty() &&
                    !layout.contains("Homescreen") &&
                    Some(&layout) != initial.as_ref()
                {
                    break;
                }
                thread::sleep(Duration::from_millis(50));
            }
            let mut req = DebugLinkDecision::new();
            req.set_button(DebugButton::YES);
            debuglink.send_message(req).expect("Failed to confirm dialog");
        });
        DialogConfirmer { stop, thread: Some(thread) }
    }

    /// Read the code entry pairing code from the emulator.
    fn get_pairing_code(channel_id: u16) -> String {
        let mut debuglink = connect_debuglink();
        let mut req = DebugLinkGetPairingInfo::new();
        req.set_channel_id(channel_id.to_be_bytes().to_vec());
        let info: DebugLinkPairingInfo = debuglink.call(req).expect("Failed to get pairing info");
        format!("{:06}", info.code_entry_code())
    }

    #[test]
    #[serial]
    fn test_thp_pairing_and_credential() {
        let mut config = test_config();
        let mut emulator = connect_emulator(&config);
        if emulator.protocol_version() != ProtocolVersion::Thp {
            return;
        }
        assert!(emulator.needs_pairing());
        // Operations are not possible before pairing.
        assert!(matches!(emulator.features(), Err(Error::Thp(ThpError::NotPaired))));

        // Pair using code entry, the user needs to confirm pairing first.
        let channel_id = emulator.thp_channel_id().unwrap();
        let confirm = confirm_next_dialog();
        let mut pairing = emulator.pair_code_entry().unwrap();
        confirm.join();
        // Wrong code format is rejected before anything is sent.
        assert!(matches!(pairing.send_code("12345"), Err(Error::Thp(ThpError::InvalidCode))));
        assert!(matches!(pairing.send_code("12345a"), Err(Error::Thp(ThpError::InvalidCode))));
        let code = get_pairing_code(channel_id);
        pairing.send_code(&code).expect("Pairing failed");
        // Sending the code again does not break the channel.
        assert!(matches!(pairing.send_code(&code), Err(Error::Thp(ThpError::InvalidState(_)))));
        assert!(!emulator.needs_pairing());
        // Autoconnect credential cannot be requested after pairing, the channel remains usable.
        assert!(matches!(
            emulator.request_credential(true),
            Err(Error::Thp(ThpError::InvalidState(_)))
        ));

        let credential = emulator.request_credential(false).expect("No credential");
        emulator.new_session(Passphrase::Standard).expect("Failed to open the wallet");
        assert!(emulator.features().unwrap().initialized());
        get_test_address(&mut emulator);
        drop(emulator);

        // Connecting without the credential requires pairing again.
        let emulator = connect_emulator(&config);
        assert!(emulator.needs_pairing());
        drop(emulator);

        // Connect using the credential. The user may need to confirm the connection.
        config.credentials.push(credential);
        let mut emulator = connect_emulator(&config);
        assert!(!emulator.needs_pairing());
        confirm_with_debuglink(&mut emulator);
        emulator.new_session(Passphrase::Standard).expect("Failed to open the wallet");
        emulator.ping("hello").unwrap();

        // A message that is too long is rejected, the channel remains usable.
        assert!(matches!(
            emulator.ping(&"x".repeat(60000)),
            Err(Error::TransportSendMessage(transport::error::Error::Thp(
                transport::error::ThpChannelError::InvalidMessage(_)
            )))
        ));
        emulator.ping("hello").unwrap();
    }

    #[test]
    #[serial]
    fn test_thp_pairing_started_once() {
        let mut emulator = connect_emulator(&test_config());
        if emulator.protocol_version() != ProtocolVersion::Thp {
            return;
        }
        let confirm = confirm_next_dialog();
        // Start pairing, but abandon it.
        let _ = emulator.pair_code_entry().unwrap();
        confirm.join();
        // The device does not allow selecting the pairing method again.
        assert!(matches!(emulator.pair_code_entry(), Err(Error::Thp(ThpError::InvalidState(_)))));
        // Cancel pairing using the only button on the code screen.
        confirm_current_dialog().join();
    }

    #[test]
    #[serial]
    fn test_thp_pairing_cancelled_on_device() {
        let mut emulator = connect_emulator(&test_config());
        if emulator.protocol_version() != ProtocolVersion::Thp {
            return;
        }
        let channel_id = emulator.thp_channel_id().unwrap();
        let confirm = confirm_next_dialog();
        let mut pairing = emulator.pair_code_entry().unwrap();
        confirm.join();
        let code = get_pairing_code(channel_id);

        // The only button on the code screen cancels pairing. The device then sends a failure
        // without waiting for the host's next message.
        confirm_current_dialog().join();
        thread::sleep(Duration::from_millis(500));

        match pairing.send_code(&code) {
            Err(Error::FailureResponse(f)) => {
                assert_eq!(f.code(), protos::failure::FailureType::Failure_ActionCancelled)
            }
            other => panic!("unexpected result: {other:?}"),
        }
        assert!(emulator.needs_pairing());
        // The channel was closed, which is reported rather than the missing pairing.
        assert!(matches!(
            emulator.features(),
            Err(Error::TransportSendMessage(transport::error::Error::Thp(
                transport::error::ThpChannelError::ChannelClosed
            )))
        ));
    }

    fn get_test_address(emulator: &mut Trezor) -> bitcoin::Address {
        let path = DerivationPath::from_str("m/44'/1'/0'/0/0").unwrap();
        emulator
            .get_address(&path, InputScriptType::SPENDADDRESS, bitcoin::Network::Testnet, false)
            .unwrap()
    }

    fn set_passphrase_protection(emulator: &mut Trezor, enabled: bool) {
        emulator
            .apply_settings(None, Some(enabled), None, None)
            .expect("Failed to change passphrase protection");
    }

    /// Opening a passphrase wallet works the same regardless of the protocol.
    #[test]
    #[serial]
    fn test_new_session() {
        /// The fingerprint of the root key of the SLIP-14 wallet of the emulator.
        const STANDARD_FINGERPRINT: [u8; 4] = [0x5c, 0x9e, 0x22, 0x8d];

        let mut emulator = init_emulator();
        let standard = get_test_address(&mut emulator);
        assert_eq!(emulator.root_fingerprint().unwrap(), STANDARD_FINGERPRINT);

        // Passphrase protection is disabled.
        assert!(matches!(
            emulator.new_session(Passphrase::Host("TREZOR".to_owned())),
            Err(Error::Passphrase(_))
        ));
        emulator.new_session(Passphrase::Auto).unwrap();
        assert_eq!(get_test_address(&mut emulator), standard);

        set_passphrase_protection(&mut emulator, true);
        // Disable passphrase protection even if the test fails.
        struct Restore;
        impl Drop for Restore {
            fn drop(&mut self) {
                set_passphrase_protection(&mut init_emulator(), false);
            }
        }
        let _restore = Restore;

        emulator.new_session(Passphrase::Host("TREZOR".to_owned())).unwrap();
        let hidden = get_test_address(&mut emulator);
        assert_ne!(hidden, standard);
        let hidden_fingerprint = emulator.root_fingerprint().unwrap();
        assert_ne!(hidden_fingerprint, STANDARD_FINGERPRINT);

        // The passphrase is normalized, "é" as a single character opens the same wallet as "e"
        // with a combining accent.
        let composed = Passphrase::Host("caf\u{e9}".to_owned());
        emulator.new_session(composed).unwrap();
        let address = get_test_address(&mut emulator);
        let decomposed = Passphrase::Host("cafe\u{301}".to_owned());
        emulator.new_session(decomposed).unwrap();
        assert_eq!(get_test_address(&mut emulator), address);
        assert_ne!(address, hidden);

        emulator.new_session(Passphrase::Standard).unwrap();
        assert_eq!(get_test_address(&mut emulator), standard);
        assert_eq!(emulator.root_fingerprint().unwrap(), STANDARD_FINGERPRINT);
    }

    #[test]
    #[serial]
    fn test_thp_sessions() {
        let mut emulator = connect_paired();
        if emulator.protocol_version() != ProtocolVersion::Thp {
            return;
        }
        // Operations that need the seed fail until a session is opened.
        let path = DerivationPath::from_str("m/44'/1'/0'/0/0").unwrap();
        assert!(matches!(
            emulator.get_address(
                &path,
                InputScriptType::SPENDADDRESS,
                bitcoin::Network::Testnet,
                false
            ),
            Err(Error::FailureResponse(_))
        ));
        emulator.new_session(Passphrase::Standard).expect("Failed to open the wallet");
        let standard = get_test_address(&mut emulator);

        // Passphrase wallet has different addresses. Unlike `new_session`, this does not check
        // that passphrase protection is enabled, which the firmware ignores.
        emulator
            .thp_create_session(Some("TREZOR".to_owned()), false)
            .expect("Failed to create session");
        let hidden = get_test_address(&mut emulator);
        assert_ne!(standard, hidden);

        // Failed session creation keeps the current session.
        assert!(matches!(
            emulator.thp_create_session(Some("TREZOR".to_owned()), true),
            Err(Error::FailureResponse(_))
        ));
        assert_eq!(get_test_address(&mut emulator), hidden);
    }

    #[test]
    #[serial]
    fn test_bitcoin_address() {
        let mut emulator = init_emulator();
        assert_eq!(emulator.features().expect("Failed to get features").label(), "SLIP-0014");
        let path = DerivationPath::from_str("m/44'/1'/0'/0/0").expect("Failed to parse path");
        let address = emulator
            .get_address(&path, InputScriptType::SPENDADDRESS, bitcoin::Network::Testnet, false)
            .expect("Failed to get address");
        assert_eq!(address.to_string(), "mvbu1Gdy8SUjTenqerxUaZyYjmveZvt33q");
    }

    /// The button callback is called when the user needs to confirm on the device.
    #[test]
    #[serial]
    fn test_button_callback() {
        let mut emulator = init_emulator();
        let confirmations = confirm_with_debuglink(&mut emulator);
        let path = DerivationPath::from_str("m/44'/1'/0'/0/0").unwrap();
        let address = emulator
            .get_address(&path, InputScriptType::SPENDADDRESS, bitcoin::Network::Testnet, true)
            .unwrap();
        assert_eq!(address.to_string(), "mvbu1Gdy8SUjTenqerxUaZyYjmveZvt33q");
        assert!(confirmations.load(Ordering::Relaxed) > 0);
    }

    #[test]
    #[serial]
    fn test_sign_message() {
        use bitcoin::{
            hashes::Hash, secp256k1::Secp256k1, sign_message::signed_msg_hash, Address,
            CompressedPublicKey, Network,
        };

        let mut emulator = init_emulator();
        // "é" as "e" with a combining accent, signed normalized to a single character.
        let message = "Hello, world! e\u{301}";
        let digest = signed_msg_hash("Hello, world! \u{e9}").to_byte_array();
        let digest = bitcoin::secp256k1::Message::from_digest(digest);
        for (path, script_type) in [
            ("m/44h/1h/0h/0/0", InputScriptType::SPENDADDRESS),
            ("m/49h/1h/0h/0/0", InputScriptType::SPENDP2SHWITNESS),
            ("m/84h/1h/0h/0/0", InputScriptType::SPENDWITNESS),
        ] {
            let path = DerivationPath::from_str(path).unwrap();
            let (address, signature) = emulator
                .sign_message(message.to_owned(), &path, script_type, Network::Testnet)
                .expect("Failed to sign message");
            // The key recovered from the signature belongs to the address.
            let key = Secp256k1::verification_only().recover_ecdsa(&digest, &signature).unwrap();
            let key = CompressedPublicKey(key);
            let expected = match script_type {
                InputScriptType::SPENDADDRESS => Address::p2pkh(key, Network::Testnet),
                InputScriptType::SPENDP2SHWITNESS => Address::p2shwpkh(&key, Network::Testnet),
                _ => Address::p2wpkh(&key, Network::Testnet),
            };
            assert_eq!(address, expected, "{script_type:?}");
        }
    }

    /// The key of the emulator at `path`.
    fn device_key(
        emulator: &mut Trezor,
        path: &str,
    ) -> (DerivationPath, bitcoin::CompressedPublicKey) {
        let path = DerivationPath::from_str(path).unwrap();
        let xpub = emulator.get_public_key(&path, bitcoin::Network::Testnet, false).unwrap();
        (path, bitcoin::CompressedPublicKey(xpub.public_key))
    }

    #[test]
    #[serial]
    fn test_sign_tx() {
        use bitcoin::{
            bip32::Fingerprint,
            ecdsa,
            hashes::Hash,
            psbt::Psbt,
            script::PushBytes,
            secp256k1::{schnorr, Message, Secp256k1, XOnlyPublicKey},
            sighash::{Prevouts, SighashCache, TapSighashType},
            Amount, CompressedPublicKey, Network, OutPoint, ScriptBuf, Transaction, TxIn, TxOut,
        };
        use std::collections::BTreeMap;

        let mut emulator = init_emulator();
        let secp = Secp256k1::new();
        let mut key = |path: &str| device_key(&mut emulator, path);
        let (wpkh_path, wpkh_key) = key("m/84h/1h/0h/0/0");
        let (sh_path, sh_key) = key("m/49h/1h/0h/0/0");
        let (tr_path, tr_key) = key("m/86h/1h/0h/0/0");
        let (pkh_change_path, pkh_change_key) = key("m/44h/1h/0h/1/0");
        let (wpkh_change_path, wpkh_change_key) = key("m/84h/1h/0h/1/0");
        let (sh_change_path, sh_change_key) = key("m/49h/1h/0h/1/0");
        let (tr_change_path, tr_change_key) = key("m/86h/1h/0h/1/0");
        let wpkh_script = ScriptBuf::new_p2wpkh(&wpkh_key.wpubkey_hash());
        let redeem_script = ScriptBuf::new_p2wpkh(&sh_key.wpubkey_hash());
        let sh_script = ScriptBuf::new_p2sh(&redeem_script.script_hash());
        let tr_internal_key = XOnlyPublicKey::from(tr_key.0);
        let tr_script = ScriptBuf::new_p2tr(&secp, tr_internal_key, None);
        let sh_change_redeem_script = ScriptBuf::new_p2wpkh(&sh_change_key.wpubkey_hash());
        let tr_change_key = XOnlyPublicKey::from(tr_change_key.0);

        // A made-up previous transaction paying to the three input scripts.
        let output = |sat, script_pubkey| TxOut { value: Amount::from_sat(sat), script_pubkey };
        let prev_tx = Transaction {
            version: bitcoin::transaction::Version::TWO,
            lock_time: bitcoin::absolute::LockTime::ZERO,
            input: vec![TxIn { previous_output: OutPoint::null(), ..Default::default() }],
            output: vec![
                output(100_000, wpkh_script.clone()),
                output(100_000, sh_script),
                output(100_000, tr_script.clone()),
            ],
        };
        let payment = get_test_address(&mut emulator).script_pubkey();
        let op_return = ScriptBuf::new_op_return(<&PushBytes>::try_from(&b"hello"[..]).unwrap());
        let tx = Transaction {
            version: bitcoin::transaction::Version::TWO,
            lock_time: bitcoin::absolute::LockTime::ZERO,
            input: (0..3)
                .map(|vout| TxIn {
                    previous_output: OutPoint::new(prev_tx.compute_txid(), vout),
                    ..Default::default()
                })
                .collect(),
            output: vec![
                output(160_000, payment),
                output(0, op_return),
                output(20_000, ScriptBuf::new_p2pkh(&pkh_change_key.pubkey_hash())),
                output(50_000, ScriptBuf::new_p2wpkh(&wpkh_change_key.wpubkey_hash())),
                output(20_000, ScriptBuf::new_p2sh(&sh_change_redeem_script.script_hash())),
                output(40_000, ScriptBuf::new_p2tr(&secp, tr_change_key, None)),
            ],
        };
        let mut psbt = Psbt::from_unsigned_tx(tx).unwrap();
        for (input, utxo) in psbt.inputs.iter_mut().zip(&prev_tx.output) {
            input.non_witness_utxo = Some(prev_tx.clone());
            input.witness_utxo = Some(utxo.clone());
        }
        let fingerprint = Fingerprint::from(emulator.root_fingerprint().unwrap());
        let origin = |path: &DerivationPath| (fingerprint, path.clone());
        psbt.inputs[0].bip32_derivation.insert(wpkh_key.0, origin(&wpkh_path));
        psbt.inputs[1].bip32_derivation.insert(sh_key.0, origin(&sh_path));
        psbt.inputs[1].redeem_script = Some(redeem_script.clone());
        psbt.inputs[2].tap_key_origins.insert(tr_internal_key, (vec![], origin(&tr_path)));
        psbt.outputs[2].bip32_derivation.insert(pkh_change_key.0, origin(&pkh_change_path));
        psbt.outputs[3].bip32_derivation.insert(wpkh_change_key.0, origin(&wpkh_change_path));
        psbt.outputs[4].bip32_derivation.insert(sh_change_key.0, origin(&sh_change_path));
        psbt.outputs[4].redeem_script = Some(sh_change_redeem_script);
        psbt.outputs[5].tap_key_origins.insert(tr_change_key, (vec![], origin(&tr_change_path)));

        // The inputs are in different accounts, so the device would not hide any change. The
        // outputs paying to the device are sent as addresses.
        let account = flows::sign_tx::change_account(&mut emulator, &psbt, Network::Testnet);
        assert!(account.unwrap().is_none());

        let signed = emulator.sign_tx(&psbt, Network::Testnet).unwrap();
        // The device created the outputs from the data it received.
        assert_eq!(signed.output, psbt.unsigned_tx.output);

        let mut sighashes = SighashCache::new(&signed);
        let verify_ecdsa = |sighashes: &mut SighashCache<&Transaction>,
                            index: usize,
                            key: CompressedPublicKey,
                            script: &ScriptBuf| {
            let witness = &signed.input[index].witness;
            let signature = ecdsa::Signature::from_slice(witness.nth(0).unwrap()).unwrap();
            assert_eq!(witness.nth(1).unwrap(), key.to_bytes());
            let sighash = sighashes
                .p2wpkh_signature_hash(
                    index,
                    script,
                    Amount::from_sat(100_000),
                    signature.sighash_type,
                )
                .unwrap();
            let message = Message::from_digest(sighash.to_byte_array());
            secp.verify_ecdsa(&message, &signature.signature, &key.0).unwrap();
        };
        verify_ecdsa(&mut sighashes, 0, wpkh_key, &wpkh_script);
        verify_ecdsa(&mut sighashes, 1, sh_key, &redeem_script);
        assert_eq!(&signed.input[1].script_sig.as_bytes()[1..], redeem_script.as_bytes());

        let sighash = sighashes
            .taproot_key_spend_signature_hash(
                2,
                &Prevouts::All(&prev_tx.output),
                TapSighashType::Default,
            )
            .unwrap();
        let signature =
            schnorr::Signature::from_slice(signed.input[2].witness.nth(0).unwrap()).unwrap();
        let output_key = XOnlyPublicKey::from_slice(&tr_script.as_bytes()[2..]).unwrap();
        let message = Message::from_digest(sighash.to_byte_array());
        secp.verify_schnorr(&signature, &message, &output_key).unwrap();

        // Signing the PSBT adds the same ECDSA signatures, which are deterministic, under the keys
        // of the inputs, and a valid Taproot signature.
        let mut signed_psbt = psbt.clone();
        emulator.sign_psbt(&mut signed_psbt, Network::Testnet).unwrap();
        for (index, key) in [(0, wpkh_key), (1, sh_key)] {
            let witness = &signed.input[index].witness;
            let signature = ecdsa::Signature::from_slice(witness.nth(0).unwrap()).unwrap();
            let expected = BTreeMap::from([(bitcoin::PublicKey::from(key), signature)]);
            assert_eq!(signed_psbt.inputs[index].partial_sigs, expected);
            assert_eq!(signed_psbt.inputs[index].tap_key_sig, None);
        }
        let signature = signed_psbt.inputs[2].tap_key_sig.unwrap();
        assert_eq!(signature.sighash_type, TapSighashType::Default);
        secp.verify_schnorr(&signature.signature, &message, &output_key).unwrap();
        assert!(signed_psbt.inputs[2].partial_sigs.is_empty());
    }

    /// Outputs in the account of the inputs whose keys the PSBT attributes to the device are
    /// change if they pay to the device.
    #[test]
    #[serial]
    fn test_sign_tx_change() {
        use bitcoin::{
            bip32::Fingerprint,
            psbt::Psbt,
            secp256k1::{PublicKey, Secp256k1, SecretKey},
            Amount, CompressedPublicKey, Network, OutPoint, ScriptBuf, Transaction, TxIn, TxOut,
            XOnlyPublicKey,
        };
        use std::collections::BTreeMap;

        let mut emulator = init_emulator();
        let secp = Secp256k1::new();
        let fingerprint = Fingerprint::from(emulator.root_fingerprint().unwrap());
        let payment = get_test_address(&mut emulator).script_pubkey();
        let other_key = CompressedPublicKey(PublicKey::from_secret_key(
            &secp,
            &SecretKey::from_slice(&[1; 32]).unwrap(),
        ));
        let other_wallet = Fingerprint::from([1, 2, 3, 4]);

        for purpose in [44, 49, 84, 86] {
            // The output script for `key` and its redeem script.
            let script = |key: CompressedPublicKey| match purpose {
                44 => (ScriptBuf::new_p2pkh(&key.pubkey_hash()), None),
                49 => {
                    let redeem_script = ScriptBuf::new_p2wpkh(&key.wpubkey_hash());
                    (ScriptBuf::new_p2sh(&redeem_script.script_hash()), Some(redeem_script))
                }
                84 => (ScriptBuf::new_p2wpkh(&key.wpubkey_hash()), None),
                _ => (ScriptBuf::new_p2tr(&secp, XOnlyPublicKey::from(key.0), None), None),
            };
            // The origin of `key` in a PSBT input or output.
            let origins =
                |key: CompressedPublicKey, fingerprint: Fingerprint, path: &DerivationPath| {
                    let origin = (fingerprint, path.clone());
                    let (mut bip32_derivation, mut tap_key_origins) =
                        (BTreeMap::new(), BTreeMap::new());
                    if purpose == 86 {
                        tap_key_origins.insert(XOnlyPublicKey::from(key.0), (vec![], origin));
                    } else {
                        bip32_derivation.insert(key.0, origin);
                    }
                    (bip32_derivation, tap_key_origins)
                };
            let (input_path, input_key) =
                device_key(&mut emulator, &format!("m/{purpose}h/1h/0h/0/0"));
            let (change_path, change_key) =
                device_key(&mut emulator, &format!("m/{purpose}h/1h/0h/1/0"));
            let (other_account_path, other_account_key) =
                device_key(&mut emulator, &format!("m/{purpose}h/1h/1h/1/0"));
            let other_path = DerivationPath::from_str(&format!("m/{purpose}h/1h/0h/1/1")).unwrap();

            let output = |sat, script_pubkey| TxOut { value: Amount::from_sat(sat), script_pubkey };
            let (input_script, input_redeem_script) = script(input_key);
            let prev_tx = Transaction {
                version: bitcoin::transaction::Version::TWO,
                lock_time: bitcoin::absolute::LockTime::ZERO,
                input: vec![TxIn { previous_output: OutPoint::null(), ..Default::default() }],
                output: vec![output(100_000, input_script)],
            };
            // Change, a key of another wallet at a path of a change output of the device, and
            // the device in another account.
            let outputs = [
                (30_000, change_key, fingerprint, &change_path),
                (10_000, other_key, other_wallet, &other_path),
                (5_000, other_account_key, fingerprint, &other_account_path),
            ];
            let tx = Transaction {
                version: bitcoin::transaction::Version::TWO,
                lock_time: bitcoin::absolute::LockTime::ZERO,
                input: vec![TxIn {
                    previous_output: OutPoint::new(prev_tx.compute_txid(), 0),
                    ..Default::default()
                }],
                output: [output(50_000, payment.clone())]
                    .into_iter()
                    .chain(outputs.iter().map(|(sat, key, ..)| output(*sat, script(*key).0)))
                    .collect(),
            };
            let mut psbt = Psbt::from_unsigned_tx(tx).unwrap();
            psbt.inputs[0].non_witness_utxo = Some(prev_tx);
            psbt.inputs[0].redeem_script = input_redeem_script;
            (psbt.inputs[0].bip32_derivation, psbt.inputs[0].tap_key_origins) =
                origins(input_key, fingerprint, &input_path);
            for (psbt_output, (_, key, fingerprint, path)) in
                psbt.outputs[1..].iter_mut().zip(outputs)
            {
                psbt_output.redeem_script = script(key).1;
                (psbt_output.bip32_derivation, psbt_output.tap_key_origins) =
                    origins(key, fingerprint, path);
            }

            let account = flows::sign_tx::change_account(&mut emulator, &psbt, Network::Testnet);
            let account = account.unwrap().unwrap();
            let change: Vec<_> = (0..psbt.outputs.len())
                .filter(|index| account.change_output(&psbt, *index).unwrap().is_some())
                .collect();
            assert_eq!(change, [1], "{purpose}");
            let signed = emulator.sign_tx(&psbt, Network::Testnet).unwrap();
            // The device created the change output from its path, the same as in the PSBT.
            assert_eq!(signed.output, psbt.unsigned_tx.output, "{purpose}");
            // The signature added to the PSBT is valid for its outputs.
            let mut signed_psbt = psbt.clone();
            emulator.sign_psbt(&mut signed_psbt, Network::Testnet).unwrap();
            let input = &signed_psbt.inputs[0];
            let signatures = input.partial_sigs.len() + usize::from(input.tap_key_sig.is_some());
            assert_eq!(signatures, 1, "{purpose}");

            // The PSBT attributes the key of the other wallet to the device.
            (psbt.outputs[2].bip32_derivation, psbt.outputs[2].tap_key_origins) =
                origins(other_key, fingerprint, &other_path);
            let account = flows::sign_tx::change_account(&mut emulator, &psbt, Network::Testnet);
            assert!(matches!(account, Err(Error::InvalidPsbt(_))), "{purpose}");
            let unsigned = psbt.clone();
            let result = emulator.sign_psbt(&mut psbt, Network::Testnet);
            assert!(matches!(result, Err(Error::InvalidPsbt(_))), "{purpose}");
            assert_eq!(psbt, unsigned, "{purpose}");
        }
    }

    /// Sign a P2PKH input the same as in a transaction in the Bitcoin blockchain, like
    /// `test_one_one_fee` of trezorlib. The signature is deterministic.
    #[test]
    #[serial]
    fn test_sign_tx_p2pkh() {
        use bitcoin::{
            bip32::Fingerprint, consensus::encode::deserialize_hex, ecdsa, psbt::Psbt, Network,
            ScriptBuf, Transaction,
        };
        use std::collections::BTreeMap;

        let mut emulator = init_emulator();
        // Transaction b893aeed4b12227b6f5348d7f6cb84ba2cda2ba70a41933a25f363b9d2fc2cf9.
        let tx: Transaction = deserialize_hex("0100000001b5f59e2273c85b93aa9deff9bba5d7deace78610d3b0fb892a7ba6d86f36ac0d000000006b483045022100dd4dd136a70371bc9884c3c51fd52f4aed9ab8ee98f3ac7367bb19e6538096e702200c56be09c4359fc7eb494b4bdf8f2b72706b0575c4021373345b593e9661c7b6012103d7f3a07085bee09697cf03125d5c8760dfed65403dba787f1d1d8b1251af2cbeffffffff0148c40000000000001976a91419140511436e947448be994ab7fda9f98623e68e88ac00000000").unwrap();
        // Previous transaction 0dac366fd8a67b2a89fbb0d31086e7acded7a5bbf9ef9daa935bc873229ef5b5.
        let prev_tx: Transaction = deserialize_hex("0100000001dacfb5828cd2434f29d237968d4c785b8e12d6d45108df91a2fc09cc26f7f9eb000000006b4830450221009deff16fa96f178b429a8a816ca08762fd5fd2972e0090c878b36a56898ce553022055caab6afe0ed050e6dfbf91af9541166b17bda4ade447c08077902a9992f19b012102187fc04e6004c9bbe63178bc3fb3d3d6fd747f127ade47753c6f2dab37a3ac85ffffffff02f4f90000000000001976a914afbbf5e4c1315ec9f5e96428986660130dbee7b888ac05d70200000000001976a9143f1cccd6cc6174f2ac6454081d66444dc39a02bc88ac00000000").unwrap();

        let mut unsigned_tx = tx.clone();
        unsigned_tx.input[0].script_sig = ScriptBuf::new();
        let mut psbt = Psbt::from_unsigned_tx(unsigned_tx).unwrap();
        let path = DerivationPath::from_str("m/44h/0h/5h/0/9").unwrap();
        let xpub = emulator.get_public_key(&path, Network::Bitcoin, false).unwrap();
        let fingerprint = Fingerprint::from(emulator.root_fingerprint().unwrap());
        psbt.inputs[0].non_witness_utxo = Some(prev_tx);
        psbt.inputs[0].bip32_derivation.insert(xpub.public_key, (fingerprint, path));

        assert_eq!(emulator.sign_tx(&psbt, Network::Bitcoin).unwrap(), tx);

        // Signing the PSBT gives the signature in the transaction, the first push of its input
        // script.
        emulator.sign_psbt(&mut psbt, Network::Bitcoin).unwrap();
        let push = tx.input[0].script_sig.instructions().next().unwrap().unwrap();
        let signature = ecdsa::Signature::from_slice(push.push_bytes().unwrap().as_bytes());
        let key = bitcoin::PublicKey::new(xpub.public_key);
        let expected = BTreeMap::from([(key, signature.unwrap())]);
        assert_eq!(psbt.inputs[0].partial_sigs, expected);
    }

    #[test]
    #[serial]
    fn test_ecdh_shared_secret() {
        let mut emulator = init_emulator();
        assert_eq!(emulator.features().expect("Failed to get features").label(), "SLIP-0014");

        let mut ident = IdentityType::new();
        ident.set_proto("gpg".to_owned());
        ident.set_user("".to_owned());
        ident.set_host("Satoshi Nakamoto <satoshi@bitcoin.org>".to_owned());
        ident.set_port("".to_owned());
        ident.set_path("".to_owned());
        ident.set_index(0);

        let peer_public_key = Vec::from_hex("0407f2c6e5becf3213c1d07df0cfbe8e39f70a8c643df7575e5c56859ec52c45ca950499c019719dae0fda04248d851e52cf9d66eeb211d89a77be40de22b6c89d").unwrap();
        let curve_name = "secp256k1".to_owned();

        let response = emulator
            .get_ecdh_session_key(ident, peer_public_key, curve_name)
            .expect("Failed to get ECDH shared secret");

        let expected_session_key = Vec::from_hex("048125883b086746244b0d2c548860ecc723346e14c87e51dc7ba32791bc780d132dbd814fbee77134f318afac6ad6db3c5334efe6a8798628a1038195b96e82e2").unwrap();
        assert_eq!(response.session_key(), &expected_session_key);

        let expected_public_key =
            Vec::from_hex("032726ba71aa066b47fc0f90b389f8c3e02fe20b94c858395d71f260e9944e3c65")
                .unwrap();
        assert_eq!(response.public_key(), &expected_public_key);
    }

    #[test]
    #[serial]
    fn test_ethereum_sign_tx_large() {
        let mut emulator = init_emulator();
        assert_eq!(emulator.features().expect("Failed to get features").label(), "SLIP-0014");

        let signature = emulator
            .ethereum_sign_tx(
                // default ETH path
                vec![h_(44), h_(60), h_(0), 0, 0],
                vec![],
                vec![],
                vec![],
                "".to_string(),
                vec![],
                // 10kB of empty data
                vec![0; 10 * 1024],
                Some(1u64),
            )
            .unwrap();

        assert_eq!(signature.r.len(), 32);
        assert_eq!(signature.s.len(), 32);
        assert_eq!(signature.v, 38);
    }
}
