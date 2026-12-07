use super::PairingCredential;

/// Cryptography backend for `trezor-thp` based on RustCrypto and dalek crates.
pub(crate) struct RustCrypto;

impl trezor_thp::Backend for RustCrypto {
    type DH = trezor_noise_rust_crypto::X25519;
    type Cipher = trezor_noise_rust_crypto::Aes256Gcm;
    type Hash = trezor_noise_rust_crypto::Sha256;

    fn random_bytes(dest: &mut [u8]) {
        getrandom::getrandom(dest).expect("failed to obtain randomness from the operating system");
    }
}

impl trezor_thp::pairing::PairingBackend for RustCrypto {
    type Sha512 = trezor_noise_rust_crypto::Sha512;
}

impl trezor_thp::pairing::StoredCredential for PairingCredential {
    fn trezor_static_pubkey(&self) -> &[u8; 32] {
        &self.trezor_static_pubkey
    }

    fn host_static_privkey(&self) -> &[u8; 32] {
        &self.host_static_privkey
    }

    fn credential(&self) -> &[u8] {
        &self.credential
    }
}
