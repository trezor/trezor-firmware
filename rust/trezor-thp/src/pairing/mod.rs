//! Host-side helpers for the pairing and credential phases.
//!
//! Requires the `pairing` feature.
//!
//! This module implements the cryptographic parts of pairing that every host needs: credential
//! lookup for the handshake ([`CredentialList`]) and the [code entry](code_entry) pairing method.
//! Encoding and exchanging the protobuf messages is left to the application, see the
//! [pairing phase] and [credential phase] sections of the specification for the message flow.
//!
//! X25519 and SHA-256 are computed using the [`Backend`]. Code entry additionally needs SHA-512,
//! provided by [`PairingBackend`].
//!
//! [pairing phase]: https://docs.trezor.io/trezor-firmware/common/thp/specification.html#pairing-phase
//! [credential phase]: https://docs.trezor.io/trezor-firmware/common/thp/specification.html#credential-phase

pub mod code_entry;
mod elligator2;

use core::marker::PhantomData;

use crate::{
    Backend,
    channel::{Hash, PRIVKEY_LEN, PUBKEY_LEN},
    credential::{CredentialStore, FoundCredential, credential_matches, generate_privkey},
};

/// Cryptographic primitives needed by the [code entry](code_entry) pairing method in addition to
/// those of [`Backend`]. Credentials only need [`Backend`].
pub trait PairingBackend: Backend {
    /// SHA-512, used to compute the CPace generator.
    type Sha512: Hash;
}

/// Pairing credential stored by the host, see [`CredentialList`].
///
/// Implement it for the type in which your application stores credentials.
pub trait StoredCredential {
    /// `trezor_static_public_key` from the `ThpCredentialResponse`.
    fn trezor_static_pubkey(&self) -> &[u8; PUBKEY_LEN];
    /// Private key whose public key was sent in the `ThpCredentialRequest`.
    fn host_static_privkey(&self) -> &[u8; PRIVKEY_LEN];
    /// `credential` from the `ThpCredentialResponse`.
    fn credential(&self) -> &[u8];
}

/// [`CredentialStore`] that looks up a matching credential in a slice. When no credential
/// matches, a new random static key is used.
///
/// When several credentials match, the last one is used. A device keeps its static key when it
/// revokes credentials, so a credential that was appended after pairing again takes precedence
/// over the revoked one.
///
/// The key used in the handshake is available from [`CredentialList::local_static_privkey`],
/// e.g. to request a credential for it. Pass the list by mutable reference to keep access to
/// it.
pub struct CredentialList<'a, C, B> {
    credentials: &'a [C],
    local_static_privkey: Option<[u8; PRIVKEY_LEN]>,
    _backend: PhantomData<B>,
}

impl<'a, C: StoredCredential, B: Backend> CredentialList<'a, C, B> {
    pub fn new(credentials: &'a [C]) -> Self {
        Self {
            credentials,
            local_static_privkey: None,
            _backend: PhantomData,
        }
    }

    /// Static private key of the host used in the last handshake: the key of the matching
    /// credential, or the new random key.
    pub fn local_static_privkey(&self) -> Option<&[u8; PRIVKEY_LEN]> {
        self.local_static_privkey.as_ref()
    }
}

/// Encode `credential` as `ThpHandshakeCompletionReqNoisePayload` into `dest`, return the length.
fn encode_noise_payload(credential: &[u8], dest: &mut [u8]) -> Option<usize> {
    // Field 1 (host_pairing_credential), wire type 2 (length-delimited). Credentials are short
    // enough for the length to be encoded as a single-byte varint.
    const TAG: u8 = 0x0a;
    let len = u8::try_from(credential.len())
        .ok()
        .filter(|len| *len < 0x80)?;
    let total = 2 + credential.len();
    let dest = dest.get_mut(..total)?;
    dest[0] = TAG;
    dest[1] = len;
    dest[2..].copy_from_slice(credential);
    Some(total)
}

impl<C: StoredCredential, B: Backend> CredentialStore for CredentialList<'_, C, B> {
    fn lookup<'b>(
        &mut self,
        ephemeral_pubkey: &[u8],
        masked_static_pubkey: &[u8],
        dest: &'b mut [u8],
    ) -> FoundCredential<'b> {
        let (key_dest, payload_dest) = dest.split_at_mut(PRIVKEY_LEN);

        let mut found = None;
        for (i, cred) in self.credentials.iter().enumerate().rev() {
            if !credential_matches::<B>(
                cred.trezor_static_pubkey(),
                ephemeral_pubkey,
                masked_static_pubkey,
            ) {
                continue;
            }
            if let Some(len) = encode_noise_payload(cred.credential(), payload_dest) {
                log::debug!("Using credential #{}.", i);
                found = Some((*cred.host_static_privkey(), len));
                break;
            }
            log::warn!("Credential #{} is too long, ignoring.", i);
        }
        let (privkey, payload_len) = found.unwrap_or_else(|| {
            log::debug!("No matching credential found, using a new key.");
            (generate_privkey::<B>(), 0)
        });
        self.local_static_privkey = Some(privkey);

        key_dest.copy_from_slice(&privkey);
        let key_dest: &'b [u8] = key_dest;
        let payload_dest: &'b [u8] = payload_dest;
        FoundCredential {
            local_static_privkey: key_dest.try_into().unwrap(),
            auth_credential: &payload_dest[..payload_len],
        }
    }
}

impl<C: StoredCredential, B: Backend> CredentialStore for &mut CredentialList<'_, C, B> {
    fn lookup<'b>(
        &mut self,
        ephemeral_pubkey: &[u8],
        masked_static_pubkey: &[u8],
        dest: &'b mut [u8],
    ) -> FoundCredential<'b> {
        (**self).lookup(ephemeral_pubkey, masked_static_pubkey, dest)
    }
}

#[cfg(test)]
mod test {
    use super::*;
    use crate::{
        channel::{MAX_CREDENTIAL_LEN, test::RustCrypto},
        credential::{public_key, test::masked_pubkey},
    };

    impl PairingBackend for RustCrypto {
        type Sha512 = trezor_noise_rust_crypto::Sha512;
    }

    struct Cred([u8; 32], [u8; 32], Vec<u8>);

    impl StoredCredential for Cred {
        fn trezor_static_pubkey(&self) -> &[u8; PUBKEY_LEN] {
            &self.0
        }
        fn host_static_privkey(&self) -> &[u8; PRIVKEY_LEN] {
            &self.1
        }
        fn credential(&self) -> &[u8] {
            &self.2
        }
    }

    #[test]
    fn test_credential_list() {
        let trezor_pubkey = public_key::<RustCrypto>(&generate_privkey::<RustCrypto>());
        let ephemeral = public_key::<RustCrypto>(&generate_privkey::<RustCrypto>());
        let masked = masked_pubkey(&trezor_pubkey, &ephemeral);
        let other_pubkey = public_key::<RustCrypto>(&generate_privkey::<RustCrypto>());

        let credentials = [
            // A credential that was revoked, before the device was paired again.
            Cred(trezor_pubkey, [3u8; 32], vec![7, 8, 9]),
            Cred(other_pubkey, [1u8; 32], vec![1, 2, 3]),
            Cred(trezor_pubkey, [2u8; 32], vec![4, 5, 6]),
        ];
        let mut dest = [0u8; PRIVKEY_LEN + MAX_CREDENTIAL_LEN];

        let mut store = CredentialList::<_, RustCrypto>::new(&credentials);
        assert_eq!(store.local_static_privkey(), None);
        let found = store.lookup(&ephemeral, &masked, &mut dest);
        assert_eq!(found.local_static_privkey, &[2u8; 32]);
        // ThpHandshakeCompletionReqNoisePayload { host_pairing_credential: [4, 5, 6] }
        assert_eq!(found.auth_credential, &[0x0a, 0x03, 4, 5, 6]);
        assert_eq!(store.local_static_privkey(), Some(&[2u8; 32]));

        // No match, a new key is used each time.
        let mut store = CredentialList::<_, RustCrypto>::new(&credentials[1..2]);
        let found = store.lookup(&ephemeral, &masked, &mut dest);
        assert!(found.auth_credential.is_empty());
        let key = *found.local_static_privkey;
        assert_ne!(key, [1u8; 32]);
        assert_eq!(store.local_static_privkey(), Some(&key));
        store.lookup(&ephemeral, &masked, &mut dest);
        assert_ne!(store.local_static_privkey(), Some(&key));

        // Credential that does not fit is skipped.
        let credentials = [Cred(trezor_pubkey, [2u8; 32], vec![0; MAX_CREDENTIAL_LEN])];
        let mut store = CredentialList::<_, RustCrypto>::new(&credentials);
        let found = store.lookup(&ephemeral, &masked, &mut dest);
        assert!(found.auth_credential.is_empty());
        assert_ne!(found.local_static_privkey, &[2u8; 32]);
    }
}
