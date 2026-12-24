//! # Trezor API library
//!
//! ## Connecting
//!
//! Use the public top-level methods `find_devices()` and `unique()` to find devices.  When using
//! `find_devices()`, a list of different available devices is returned.  To connect to one or more
//! of them, use their `connect()` method. Connecting requires a [`Config`] with the name of the
//! application.
//!
//! Operations that need the seed require a session, see [`Trezor::new_session`].
//!
//! ## Logging
//!
//! We use the log package interface, so any logger that supports log can be attached.
//! Please be aware that `trace` logging can contain sensitive data.

#![warn(unreachable_pub, rustdoc::all)]
#![cfg_attr(not(test), warn(unused_crate_dependencies))]
#![deny(unused_must_use, rust_2018_idioms)]
#![cfg_attr(docsrs, feature(doc_cfg))]

mod config;
mod messages;

pub mod client;
pub mod error;
pub mod protos;
pub mod thp;
pub mod transport;
#[cfg(feature = "bitcoin")]
pub mod utils;

mod flows {
    #[cfg(feature = "bitcoin")]
    pub(crate) mod sign_tx;
}

pub use client::{
    ButtonRequest, ButtonRequestType, EntropyRequest, Features, Passphrase, PinMatrixRequestType,
    Trezor, TrezorResponse, WordCount,
};
pub use config::Config;
pub use error::{Error, Result, ThpError};
pub use messages::TrezorMessage;
pub use transport::ProtocolVersion;

#[cfg(feature = "tron")]
pub use client::{tron_parse_raw_transaction, TronContract};
#[cfg(feature = "bitcoin")]
pub use flows::sign_tx::SignTxProgress;
#[cfg(feature = "bitcoin")]
pub use protos::InputScriptType;

use std::fmt;
use tracing::{debug, warn};
use transport::{udp::UdpTransport, webusb::WebUsbTransport};

/// The different kind of Trezor device models.
#[derive(PartialEq, Eq, Clone, Debug, Copy)]
pub enum Model {
    TrezorLegacy,
    Trezor,
    TrezorBootloader,
    TrezorEmulator,
}

impl fmt::Display for Model {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.as_str())
    }
}

impl Model {
    pub const fn as_str(&self) -> &'static str {
        match self {
            Model::TrezorLegacy => "Trezor (legacy)",
            Model::Trezor => "Trezor",
            Model::TrezorBootloader => "Trezor (bootloader)",
            Model::TrezorEmulator => "Trezor Emulator",
        }
    }
}

/// A device found by the `find_devices()` method.  It can be connected to using the `connect()`
/// method.
#[derive(Debug)]
pub struct AvailableDevice {
    pub model: Model,
    pub debug: bool,
    transport: transport::AvailableDeviceTransport,
}

impl fmt::Display for AvailableDevice {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{} (transport: {}) (debug: {})", self.model, &self.transport, self.debug)
    }
}

impl AvailableDevice {
    /// Connect to the device.
    ///
    /// To detect the protocol, a `Cancel` message is sent to the device, unless it is a debug
    /// link. On a device using protocol v1, this aborts any operation in progress, e.g. one
    /// started by another application.
    ///
    /// For THP devices, this allocates a new channel and performs the handshake. If the device
    /// is locked, the user may be asked to unlock it, see [`Config::try_to_unlock`].
    pub fn connect(self, config: &Config) -> Result<Trezor> {
        let transport = transport::connect(&self, config).map_err(Error::TransportConnect)?;
        Ok(client::trezor_with_transport(self.model, transport))
    }
}

/// Search for all available devices.
/// Most devices will show up twice both either debugging enables or disabled.
pub fn find_devices(debug: bool) -> Vec<AvailableDevice> {
    let mut devices = vec![];

    match WebUsbTransport::find_devices(debug) {
        Ok(usb) => devices.extend(usb),
        Err(err) => {
            warn!("{}", Error::TransportConnect(err))
        }
    };

    match UdpTransport::find_devices(debug, None) {
        Ok(udp) => devices.extend(udp),
        Err(err) => {
            warn!("{}", Error::TransportConnect(err))
        }
    };

    devices
}

/// Try to get a single device.  Optionally specify whether debug should be enabled or not.
/// Can error if there are multiple or no devices available.
/// For more fine-grained device selection, use `find_devices()`.
/// When using USB mode, the device will show up both with debug and without debug, so it's
/// necessary to specify the debug option in order to find a unique one.
pub fn unique(debug: bool, config: &Config) -> Result<Trezor> {
    let mut devices = find_devices(debug);
    match devices.len() {
        0 => Err(Error::NoDeviceFound),
        1 => Ok(devices.remove(0).connect(config)?),
        _ => {
            debug!("Trezor devices found: {:?}", devices);
            Err(Error::DeviceNotUnique)
        }
    }
}

#[cfg(test)]
mod tests {
    use std::{
        str::FromStr,
        sync::{
            atomic::{AtomicBool, Ordering},
            Arc,
        },
        thread,
    };

    use bitcoin::{bip32::DerivationPath, hex::FromHex};
    use serial_test::serial;

    use crate::{
        client::handle_interaction,
        protos::{
            debug_link_decision::DebugButton, DebugLinkDecision, DebugLinkGetState, DebugLinkState,
            IdentityType,
        },
    };

    use super::*;

    fn test_config() -> Config {
        Config::new("trezor-client tests")
    }

    fn connect_emulator(config: &Config) -> Trezor {
        find_devices(false)
            .into_iter()
            .find(|t| t.model == Model::TrezorEmulator)
            .expect("No emulator found")
            .connect(config)
            .expect("Failed to connect to emulator")
    }

    fn connect_debuglink() -> Trezor {
        find_devices(true)
            .into_iter()
            .find(|t| t.model == Model::TrezorEmulator)
            .expect("No debug emulator found")
            .connect(&test_config())
            .expect("Failed to connect to debug emulator")
    }

    /// Connect to the emulator, pairing if needed.
    fn connect_paired() -> Trezor {
        let mut emulator = connect_emulator(&test_config());
        if emulator.needs_pairing() {
            with_auto_approve(|| emulator.pair_skip()).expect("Failed to pair");
        }
        emulator
    }

    fn init_emulator() -> Trezor {
        let mut emulator = connect_paired();
        emulator.new_session(Passphrase::Standard).expect("Failed to open the wallet");
        emulator
    }

    /// Spawn a background thread that continuously sends a "YES" decision to the debug link.
    fn with_auto_approve<F, T>(f: F) -> T
    where
        F: FnOnce() -> T,
    {
        let mut debuglink = connect_debuglink();

        let stop = Arc::new(AtomicBool::new(false));
        let stop_clone = stop.clone();

        let mut req = DebugLinkDecision::new();
        req.set_button(DebugButton::YES);

        thread::scope(|scope| {
            scope.spawn(move || {
                while !stop_clone.load(Ordering::Relaxed) {
                    // DebugLinkDecision has no response; send fire-and-forget then poll
                    // state (which returns when the firmware has processed the decision).
                    let _ = debuglink.send_message(req.clone());
                    let _ = debuglink
                        .call(DebugLinkGetState::new(), Box::new(|_, m: DebugLinkState| Ok(m)));
                }
            });
            let res = f();
            stop.store(true, Ordering::Relaxed);
            res
        })
    }

    #[test]
    #[serial]
    fn test_emulator_find() {
        let trezors = find_devices(false);
        assert!(!trezors.is_empty());
        assert!(trezors.iter().any(|t| t.model == Model::TrezorEmulator));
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
        assert!(["T", "Safe 3", "Safe 5", "Safe 7"].contains(&features.model()));
    }

    fn get_test_address(emulator: &mut Trezor) -> bitcoin::Address {
        let path = DerivationPath::from_str("m/44'/1'/0'/0/0").unwrap();
        emulator
            .get_address(&path, InputScriptType::SPENDADDRESS, bitcoin::Network::Testnet, false)
            .unwrap()
            .ok()
            .unwrap()
    }

    fn set_passphrase_protection(emulator: &mut Trezor, enabled: bool) {
        with_auto_approve(|| {
            let mut response = emulator.apply_settings(None, Some(enabled), None, None)?;
            loop {
                response = match response {
                    TrezorResponse::ButtonRequest(req) => req.ack()?,
                    response => return response.ok(),
                };
            }
        })
        .expect("Failed to change passphrase protection");
    }

    /// Opening a passphrase wallet works the same regardless of the protocol.
    #[test]
    #[serial]
    fn test_new_session() {
        let mut emulator = init_emulator();
        let standard = get_test_address(&mut emulator);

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

        with_auto_approve(|| emulator.new_session(Passphrase::Host("TREZOR".to_owned()))).unwrap();
        let hidden = get_test_address(&mut emulator);
        assert_ne!(hidden, standard);

        emulator.new_session(Passphrase::Standard).unwrap();
        assert_eq!(get_test_address(&mut emulator), standard);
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
            Ok(TrezorResponse::Failure(_))
        ));
        emulator.new_session(Passphrase::Standard).expect("Failed to open the wallet");
        let standard = get_test_address(&mut emulator);

        // Passphrase wallet has different addresses. Unlike `new_session`, this does not check
        // that passphrase protection is enabled, which the firmware ignores.
        with_auto_approve(|| emulator.thp_create_session(Some("TREZOR".to_owned()), false))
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
        assert_eq!(address.ok().unwrap().to_string(), "mvbu1Gdy8SUjTenqerxUaZyYjmveZvt33q");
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

        let response = with_auto_approve(|| {
            handle_interaction(
                emulator
                    .get_ecdh_session_key(ident, peer_public_key, curve_name)
                    .expect("Failed to get ECDH shared secret"),
            )
        })
        .unwrap();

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

        let signature = with_auto_approve(|| {
            emulator.ethereum_sign_tx(
                // default ETH path
                vec![44 + (1 << 31), 60 + (1 << 31), 0 + (1 << 31), 0, 0],
                vec![],
                vec![],
                vec![],
                "".to_string(),
                vec![],
                // 10kB of empty data
                vec![0; 10 * 1024],
                Some(1u64),
            )
        })
        .unwrap();

        assert_eq!(signature.r.len(), 32);
        assert_eq!(signature.s.len(), 32);
        assert_eq!(signature.v, 38);
    }

    #[cfg(feature = "tron")]
    const TRON_RAW_DATA_HEX: &str = "0a02e94222086394747da9fee42140c08afee680335a68080112640a2d747970652e676f6f676c65617069732e636f6d2f70726f746f636f6c2e5472616e73666572436f6e747261637412330a1541f2cd810c48c401d392ead3c6e1e1cb9f57750a5812154141f82674a30ae1328745d08afe2d1a0a2419528318c095d20870e0b5fae68033";

    #[cfg(feature = "tron")]
    const TRON_PATH: [u32; 5] = [44 | (1 << 31), 195 | (1 << 31), 1 << 31, 0, 0];

    #[cfg(feature = "tron")]
    #[test]
    fn test_tron_parse_raw_transaction() {
        let raw = hex::decode(TRON_RAW_DATA_HEX).expect("valid hex");
        let (tx, contract) = crate::tron_parse_raw_transaction(&raw).expect("parse raw tx");

        assert_eq!(tx.ref_block_bytes(), hex::decode("e942").unwrap());
        assert_eq!(tx.ref_block_hash(), hex::decode("6394747da9fee421").unwrap());
        assert_eq!(tx.expiration(), 1752562632000);
        assert_eq!(tx.timestamp(), 1752562572000);

        match contract {
            crate::TronContract::Transfer(c) => {
                assert_eq!(c.amount(), 18123456);
                assert_eq!(
                    c.owner_address(),
                    hex::decode("41f2cd810c48c401d392ead3c6e1e1cb9f57750a58").unwrap()
                );
                assert_eq!(
                    c.to_address(),
                    hex::decode("4141f82674a30ae1328745d08afe2d1a0a24195283").unwrap()
                );
            }
            other => panic!("expected transfer contract, got {:?}", other),
        }
    }

    #[cfg(feature = "tron")]
    #[test]
    #[serial]
    fn test_tron_address() {
        let mut emulator = init_emulator();
        let address = emulator
            .tron_get_address(TRON_PATH.to_vec(), false, false)
            .expect("Failed to get Tron address");
        assert_eq!(address, "TY72iA3SBtrds3QLYsS7LwYfkzXwAXCRWT");
    }

    #[cfg(feature = "tron")]
    #[test]
    #[serial]
    fn test_tron_sign_tx() {
        let mut emulator = init_emulator();
        let raw = hex::decode(TRON_RAW_DATA_HEX).expect("valid hex");
        let (tx, contract) = crate::tron_parse_raw_transaction(&raw).expect("parse raw tx");

        let signature = with_auto_approve(|| {
            emulator
                .tron_sign_tx(tx, contract, TRON_PATH.to_vec(), false)
                .expect("Failed to sign Tron transaction")
        });

        let expected = hex::decode(
            "a7f8602b02413e9dded0170daa5b4ada9a2679198af276be456f4faea1bc326f5070789bec5e6471de3f726f4fe0c9daced8df183e4a62804db26d5650c59a521c",
        )
        .unwrap();
        assert_eq!(signature, expected);
    }
}
