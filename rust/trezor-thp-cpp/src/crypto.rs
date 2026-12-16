//! Cryptography backend of the C++ API.

use trezor_thp::{
    Backend,
    pairing::code_entry::{self, CodeEntryBackend},
};

/// [`Backend`] using RustCrypto and the operating system's random number generator.
pub(crate) struct RustCrypto;

impl Backend for RustCrypto {
    type Cipher = trezor_noise_rust_crypto::Aes256Gcm;
    type DH = trezor_noise_rust_crypto::X25519;
    type Hash = trezor_noise_rust_crypto::Sha256;

    fn random_bytes(dest: &mut [u8]) {
        // A panic would abort the C++ application, but without randomness there is nothing
        // to do anyway.
        getrandom::fill(dest).expect("Failed to get random bytes");
    }
}

impl CodeEntryBackend for RustCrypto {
    type Sha512 = trezor_noise_rust_crypto::Sha512;

    fn elligator2(input: &[u8; 32]) -> [u8; 32] {
        code_entry::elligator2(input)
    }
}
