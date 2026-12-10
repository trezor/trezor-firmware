//! # Trezor API library
//!
//! ## Connecting
//!
//! Use the public top-level methods `find_devices()` and `unique()` to find devices.  When using
//! `find_devices()`, a list of different available devices is returned.  To connect to one or more
//! of them, use their `connect()` method. Connecting requires a [`Config`] with the name of the
//! application.
//!
//! The DebugLink of the emulator or of a device with debug firmware is available using
//! [`AvailableDevice::connect_debuglink`] or [`Trezor::debuglink`].
//!
//! Operations that need the seed require a session, see [`Trezor::new_session`].
//!
//! ## Logging
//!
//! We use the [`tracing`] crate, so any subscriber that supports it can be attached.
//! Please be aware that `trace` logging can contain sensitive data.

#![warn(unreachable_pub, rustdoc::all)]
#![cfg_attr(not(test), warn(unused_crate_dependencies))]
#![deny(unused_must_use, rust_2018_idioms)]
#![cfg_attr(docsrs, feature(doc_cfg))]

mod config;
mod messages;

pub mod client;
pub mod error;
pub mod protocol;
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
    ButtonRequest, ButtonRequestType, CodeEntryPairing, EntropyRequest, Features, Passphrase,
    PinMatrixRequestType, Trezor, TrezorResponse, WordCount,
};
pub use config::Config;
pub use error::{Error, Result, ThpError};
pub use messages::TrezorMessage;
pub use protocol::ProtocolVersion;
pub use thp::PairingCredential;

#[cfg(feature = "bitcoin")]
pub use flows::sign_tx::SignTxProgress;
#[cfg(feature = "bitcoin")]
pub use protos::InputScriptType;

use protocol::Protocol;
use std::fmt;
use tracing::{debug, warn};

/// A device found by the `find_devices()` method.  It can be connected to using the `connect()`
/// method. The model of the device is reported in its features, see [`Trezor::features`].
#[derive(Clone, Debug)]
pub struct AvailableDevice {
    transport: transport::AvailableDeviceTransport,
}

impl fmt::Display for AvailableDevice {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let kind = if self.is_emulator() {
            "Trezor Emulator"
        } else if self.in_bootloader() {
            "Trezor (bootloader)"
        } else {
            "Trezor"
        };
        write!(f, "{} (transport: {})", kind, &self.transport)
    }
}

impl AvailableDevice {
    /// True if the device is the emulator, which is connected over UDP.
    pub fn is_emulator(&self) -> bool {
        matches!(self.transport, transport::AvailableDeviceTransport::Udp(_))
    }

    /// True if the device is in bootloader mode. Not detected for the emulator.
    pub fn in_bootloader(&self) -> bool {
        matches!(&self.transport, transport::AvailableDeviceTransport::WebUsb(t) if t.bootloader)
    }

    /// Connect to the device.
    ///
    /// To detect the protocol, a `Cancel` message is sent to the device. On a device using
    /// protocol v1, this aborts any operation in progress, e.g. one started by another
    /// application.
    ///
    /// For THP devices, this allocates a new channel and performs the handshake, using a
    /// matching credential from `config` if there is one. If the device is locked, the user
    /// may be asked to unlock it, see [`Config::try_to_unlock`].
    pub fn connect(self, config: &Config) -> Result<Trezor> {
        let link = self.transport.open_link().map_err(Error::TransportConnect)?;
        let protocol = Protocol::connect(link, config).map_err(Error::TransportConnect)?;
        Ok(client::new_trezor(Some(self), protocol))
    }

    /// Connect to the DebugLink of the device, which is available on the emulator and on
    /// devices with debug firmware. It can be used together with a connection made by
    /// [`AvailableDevice::connect`].
    ///
    /// The DebugLink always uses protocol v1 and does not require pairing.
    pub fn connect_debuglink(&self) -> Result<Trezor> {
        let link = self.transport.open_debuglink().map_err(Error::TransportConnect)?;
        Ok(client::new_trezor(Some(self.clone()), Protocol::v1(link)))
    }
}

/// Search for all available devices.
pub fn find_devices() -> Vec<AvailableDevice> {
    let mut devices = vec![];

    match transport::webusb::find_devices() {
        Ok(usb) => devices.extend(usb),
        Err(err) => {
            warn!("{}", Error::TransportConnect(err))
        }
    };

    match transport::udp::find_devices(None) {
        Ok(udp) => devices.extend(udp),
        Err(err) => {
            warn!("{}", Error::TransportConnect(err))
        }
    };

    devices
}

/// Try to get a single device.
/// Can error if there are multiple or no devices available.
/// For more fine-grained device selection, use `find_devices()`.
pub fn unique(config: &Config) -> Result<Trezor> {
    let mut devices = find_devices();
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
        time::{Duration, Instant},
    };

    use bitcoin::{bip32::DerivationPath, hex::FromHex};
    use serial_test::serial;

    use crate::{
        client::handle_interaction,
        protos::{
            debug_link_decision::DebugButton, debug_link_get_state::DebugWaitType,
            DebugLinkDecision, DebugLinkGetPairingInfo, DebugLinkGetState, DebugLinkPairingInfo,
            DebugLinkState, IdentityType,
        },
    };

    use super::*;

    fn test_config() -> Config {
        Config::new("trezor-client tests")
    }

    fn find_emulator() -> AvailableDevice {
        find_devices().into_iter().find(|t| t.is_emulator()).expect("No emulator found")
    }

    fn connect_emulator(config: &Config) -> Trezor {
        find_emulator().connect(config).expect("Failed to connect to emulator")
    }

    fn connect_debuglink() -> Trezor {
        find_emulator().connect_debuglink().expect("Failed to connect to DebugLink")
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

    /// Spawn a background thread that continuously sends a "YES" decision to the DebugLink.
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
        let trezors = find_devices();
        assert!(!trezors.is_empty());
        assert!(trezors.iter().any(|t| t.is_emulator()));
    }

    #[test]
    #[serial]
    fn test_debuglink() {
        let emulator = connect_paired();
        let mut debuglink = emulator.debuglink().expect("Failed to connect to DebugLink");
        assert!(!read_layout(&mut debuglink).is_empty());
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
        let state = debuglink
            .call(req, Box::new(|_, m: DebugLinkState| Ok(m)))
            .and_then(|r| r.ok())
            .expect("Failed to read layout");
        state.tokens.concat()
    }

    /// Spawn a thread that confirms the first dialog shown after this call, i.e. a layout
    /// different from the current one that is not the homescreen. Call it before the request
    /// that shows the dialog.
    ///
    /// Unlike `with_auto_approve`, this doesn't confirm any further screens, e.g. the pairing
    /// code screen, which would cancel pairing when confirmed.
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
        let info = debuglink
            .call(req, Box::new(|_, m: DebugLinkPairingInfo| Ok(m)))
            .expect("Failed to get pairing info")
            .ok()
            .expect("Failed to get pairing info");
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
        with_auto_approve(|| emulator.new_session(Passphrase::Standard))
            .expect("Failed to open the wallet");
        assert!(matches!(emulator.ping("hello").unwrap(), TrezorResponse::Ok(())));

        // A message that is too long is rejected, the channel remains usable.
        assert!(matches!(
            emulator.ping(&"x".repeat(60000)),
            Err(Error::TransportSendMessage(transport::error::Error::Thp(
                transport::error::ThpChannelError::InvalidMessage(_)
            )))
        ));
        assert!(matches!(emulator.ping("hello").unwrap(), TrezorResponse::Ok(())));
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
                vec![44 + (1 << 31), 60 + (1 << 31), 1 << 31, 0, 0],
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
}
