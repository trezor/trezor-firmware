#![doc = include_str!("../README.md")]

mod channel;
mod credential;
mod crypto;
mod error;
mod logger;
mod pairing;

use trezor_thp::{
    channel::{HANDSHAKE_HASH_LEN, PRIVKEY_LEN, PUBKEY_LEN},
    pairing::code_entry::{self, CHALLENGE_LEN},
};

use channel::Channel;
use crypto::RustCrypto;
use error::{Error, LinkError};
use logger::set_logger;
use pairing::CodeEntry;

// The lengths are written as literals in the bridge.
const _: () = assert!(HANDSHAKE_HASH_LEN == 32);
const _: () = assert!(PRIVKEY_LEN == 32);
const _: () = assert!(PUBKEY_LEN == 32);
const _: () = assert!(CHALLENGE_LEN == 16);

#[cxx::bridge(namespace = "trezor_thp")]
mod ffi {
    /// Settings of a channel, start with `default_config()`.
    #[derive(Clone, Debug)]
    struct Config {
        /// Maximum number of retransmissions of a message before giving up.
        max_retransmissions: u8,
        /// How long to wait for the channel allocation response before sending another
        /// request, in milliseconds.
        allocation_timeout_ms: u32,
        /// How many times to send the channel allocation request.
        allocation_attempts: u8,
        /// Maximum time to wait before retransmitting when the device reports it is busy, in
        /// milliseconds.
        max_busy_backoff_ms: u32,
        /// How long to wait for a response from the device, in milliseconds, at most one
        /// hour. The device may be waiting for the user, e.g. to unlock it or to confirm an
        /// action. `Channel::open()` fails if the handshake does not finish in time,
        /// `Channel::read()` returns false.
        response_timeout_ms: u32,
        /// If the device is locked, ask the user to unlock it during the handshake. Otherwise
        /// the handshake fails with the `DEVICE_LOCKED` transport error.
        try_to_unlock: bool,
    }

    /// Application message.
    #[derive(Clone, Debug, Default)]
    struct Message {
        session_id: u8,
        message_type: u16,
        /// The message encoded using protobuf.
        payload: Vec<u8>,
    }

    /// Pairing credential issued by a Trezor, which allows connecting without pairing, see
    /// `ThpCredentialResponse`.
    #[derive(Clone)]
    struct Credential {
        /// Static public key of the Trezor that issued the credential.
        trezor_static_pubkey: [u8; 32],
        /// Static private key of the host, keep it secret.
        host_static_privkey: [u8; 32],
        /// The credential issued by the Trezor.
        credential: Vec<u8>,
    }

    /// Severity of a log message, see `set_logger()`.
    #[derive(Debug)]
    #[repr(u8)]
    enum LogLevel {
        Error = 1,
        Warn = 2,
        Info = 3,
        Debug = 4,
        Trace = 5,
    }

    /// Fields of `ThpCodeEntryCpaceHostTag`, see `CodeEntry::cpace_host_tag()`.
    #[derive(Debug)]
    struct CpaceHostTag {
        cpace_host_public_key: [u8; 32],
        tag: [u8; 32],
    }

    unsafe extern "C++" {
        include!("trezor_thp_interfaces.h");

        /// Packet-oriented connection to the device, implemented by the application.
        type Link;

        fn write_packet(self: Pin<&mut Link>, packet: &[u8]) -> Result<()>;
        fn read_packet(self: Pin<&mut Link>, buffer: &mut [u8], timeout_ms: u32) -> Result<usize>;
        fn packet_len(self: &Link) -> usize;

        /// Receives log messages of the library, implemented by the application.
        type Logger;

        fn log(self: &Logger, level: LogLevel, target: &str, message: &str);
    }

    extern "Rust" {
        /// Settings that suit most applications.
        fn default_config() -> Config;

        /// Pass log messages of the library with `max_level` or more severe to `logger`,
        /// replacing the previous logger. If `logger` is null, logging is disabled, which is
        /// the default.
        fn set_logger(logger: UniquePtr<Logger>, max_level: LogLevel);

        /// THP channel of the host, in the pairing phase after `Channel::open()`.
        ///
        /// 1. Open the channel using `Channel::open()`.
        /// 2. If `needs_pairing()`, pair, see `CodeEntry`. Then request a credential for
        ///    `host_static_pubkey()` and store it, see `Credential`.
        /// 3. Send `ThpEndRequest` and call `end_pairing()` after `ThpEndResponse`.
        /// 4. Exchange application messages using `write()` and `read()`.
        ///
        /// Methods throw `rust::Error` on failure.
        type Channel;

        /// Allocate a channel on `link` and perform the handshake. The device may ask the
        /// user to unlock it, see `Config`.
        ///
        /// The host uses the last of `credentials` issued by the device, so that it does not
        /// need to pair. If none matches, a new random static key is used.
        ///
        /// Only devices supporting protocol version 2.1 or newer are supported, which only very
        /// old firmware does not.
        #[Self = "Channel"]
        fn open(
            link: UniquePtr<Link>,
            credentials: &[Credential],
            config: &Config,
        ) -> Result<Box<Channel>>;

        /// The device's `ThpDeviceProperties` protobuf message.
        fn device_properties(self: &Channel) -> &[u8];

        /// Identifier of the channel.
        fn channel_id(self: &Channel) -> u16;

        /// Hash of the handshake, needed for pairing.
        fn handshake_hash(self: &Channel) -> [u8; 32];

        /// True if the device did not accept any of the credentials in the handshake, so that
        /// the host has to pair. Not changed by pairing.
        fn needs_pairing(self: &Channel) -> bool;

        /// Static private key of the host used in the handshake: the key of the accepted
        /// credential, or the new random one. Store it with the credential.
        fn host_static_privkey(self: &Channel) -> [u8; 32];

        /// Public key of `host_static_privkey()`, for `host_static_public_key` in
        /// `ThpCredentialRequest`.
        fn host_static_pubkey(self: &Channel) -> [u8; 32];

        /// Call after the device sends `ThpEndResponse`, which ends the pairing and credential
        /// phase. This crate does not decode the messages.
        fn end_pairing(self: &mut Channel);

        /// Send a message and wait until the device acknowledges it.
        fn write(
            self: &mut Channel,
            session_id: u8,
            message_type: u16,
            payload: &[u8],
        ) -> Result<()>;

        /// Wait for a message from the device and store it in `message`. Returns false if no
        /// message arrives within `Config::response_timeout_ms`, call the method again to
        /// continue waiting.
        fn read(self: &mut Channel, message: &mut Message) -> Result<bool>;

        /// State of the code entry pairing method, host side.
        ///
        /// 1. Send `ThpSelectMethod(CodeEntry)`, receive `ThpCodeEntryCommitment`.
        /// 2. Create `CodeEntry` using the commitment, send `challenge()` in
        ///    `ThpCodeEntryChallenge`.
        /// 3. Receive `ThpCodeEntryCpaceTrezor`, pass its public key to
        ///    `set_cpace_trezor_public_key()`. The Trezor now displays the code.
        /// 4. Ask the user to rewrite the code, see `parse_code()`. Compute fields of
        ///    `ThpCodeEntryCpaceHostTag` using `cpace_host_tag()` and send it.
        /// 5. Receive `ThpCodeEntrySecret` and check it using `verify_secret()`. If the check
        ///    passes, the host is paired.
        type CodeEntry;

        /// Start code entry pairing after receiving `ThpCodeEntryCommitment`. Generates a
        /// random challenge.
        #[Self = "CodeEntry"]
        fn create(handshake_hash: &[u8; 32], commitment: &[u8]) -> Result<Box<CodeEntry>>;

        /// The challenge to send in `ThpCodeEntryChallenge`.
        fn challenge(self: &CodeEntry) -> [u8; 16];

        /// Set `cpace_trezor_public_key` received in `ThpCodeEntryCpaceTrezor`.
        fn set_cpace_trezor_public_key(self: &mut CodeEntry, public_key: &[u8]) -> Result<()>;

        /// Compute `ThpCodeEntryCpaceHostTag` from the code entered by the user.
        fn cpace_host_tag(self: &mut CodeEntry, code: u32) -> Result<CpaceHostTag>;

        /// Verify `secret` received in `ThpCodeEntrySecret`: check that the Trezor committed
        /// to it before seeing the challenge, and that the code entered by the user was
        /// derived from it. If the verification fails, the pairing must be aborted.
        fn verify_secret(self: &CodeEntry, secret: &[u8]) -> Result<()>;

        /// Parse the code entered by the user into `value`. Returns false unless it consists
        /// of exactly 6 digits. Whitespace is ignored, the Trezor shows the code as `123 456`.
        fn parse_code(code: &str, value: &mut u32) -> bool;
    }
}

fn default_config() -> ffi::Config {
    channel::config_to_ffi(&Default::default())
}

fn parse_code(code: &str, value: &mut u32) -> bool {
    code_entry::parse_code(code)
        .map(|code| *value = code)
        .is_some()
}

#[cfg(test)]
mod test {
    use super::*;

    #[test]
    fn test_parse_code() {
        let mut value = 0;
        assert!(parse_code("012 345\n", &mut value));
        assert_eq!(value, 12345);
        assert!(!parse_code("12345", &mut value));
        assert_eq!(value, 12345);
    }

    #[test]
    fn test_default_config() {
        let config = default_config();
        let converted = channel::config_from_ffi(&config);
        assert_eq!(
            channel::config_to_ffi(&converted).response_timeout_ms,
            600_000
        );
        assert!(config.try_to_unlock);
    }
}
