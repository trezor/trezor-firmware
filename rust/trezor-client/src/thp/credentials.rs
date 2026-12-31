//! Lookup of the pairing credential for the handshake.

use super::{crypto::RustCrypto, PairingCredential};
use crate::protos::ThpHandshakeCompletionReqNoisePayload;
use protobuf::Message;
use tracing::{debug, warn};
use trezor_thp::{
    channel::PRIVKEY_LEN,
    credential::{self, CredentialStore, FoundCredential},
};

/// [`CredentialStore`] that looks up a matching credential in a slice, e.g.
/// [`crate::Config::credentials`]. When no credential matches, a new random static key is used.
///
/// When several credentials match, the last one is used. A device keeps its static key when it
/// revokes credentials, so a credential that was appended after pairing again takes precedence
/// over the revoked one.
///
/// The key used in the handshake is available from [`CredentialList::local_static_privkey`],
/// e.g. to request a credential for it. Pass the list by mutable reference to keep access to
/// it.
pub(crate) struct CredentialList<'a> {
    credentials: &'a [PairingCredential],
    local_static_privkey: Option<[u8; PRIVKEY_LEN]>,
}

impl<'a> CredentialList<'a> {
    pub(crate) fn new(credentials: &'a [PairingCredential]) -> Self {
        Self { credentials, local_static_privkey: None }
    }

    /// Static private key of the host used in the last handshake: the key of the matching
    /// credential, or the new random key.
    pub(crate) fn local_static_privkey(&self) -> Option<&[u8; PRIVKEY_LEN]> {
        self.local_static_privkey.as_ref()
    }
}

/// Wrap `credential` in the payload of the handshake completion request, see
/// [`FoundCredential::auth_credential`].
fn encode_noise_payload(credential: &[u8]) -> Vec<u8> {
    let mut payload = ThpHandshakeCompletionReqNoisePayload::new();
    payload.set_host_pairing_credential(credential.to_vec());
    payload.write_to_bytes().expect("the payload has no required fields")
}

impl CredentialStore for CredentialList<'_> {
    fn lookup<'b>(
        &mut self,
        ephemeral_pubkey: &[u8],
        masked_static_pubkey: &[u8],
        dest: &'b mut [u8],
    ) -> FoundCredential<'b> {
        let (key_dest, payload_dest) = dest.split_at_mut(PRIVKEY_LEN);

        let mut found = None;
        for (i, cred) in self.credentials.iter().enumerate().rev() {
            if !credential::credential_matches::<RustCrypto>(
                &cred.trezor_static_pubkey,
                ephemeral_pubkey,
                masked_static_pubkey,
            ) {
                continue;
            }
            let payload = encode_noise_payload(&cred.credential);
            if let Some(dest) = payload_dest.get_mut(..payload.len()) {
                debug!("Using credential #{}.", i);
                dest.copy_from_slice(&payload);
                found = Some((cred.host_static_privkey, payload.len()));
                break;
            }
            warn!("Credential #{} is too long, ignoring.", i);
        }
        let (privkey, payload_len) = found.unwrap_or_else(|| {
            debug!("No matching credential found, using a new key.");
            (credential::generate_privkey::<RustCrypto>(), 0)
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

impl CredentialStore for &mut CredentialList<'_> {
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
mod tests {
    use super::*;
    use trezor_noise_rust_crypto::{Sha256, X25519};
    use trezor_thp::{
        channel::{Hash, U8Array, DH, MAX_CREDENTIAL_LEN},
        credential::{generate_privkey, public_key},
    };

    /// Masked static public key that the device sends in the handshake.
    fn masked_pubkey(trezor_static_pubkey: &[u8; 32], ephemeral_pubkey: &[u8; 32]) -> [u8; 32] {
        let mut hash = Sha256::default();
        hash.input(trezor_static_pubkey);
        hash.input(ephemeral_pubkey);
        let mask = <X25519 as DH>::Key::from_slice(hash.result().as_slice());
        let pubkey = <X25519 as DH>::Pubkey::from_slice(trezor_static_pubkey);
        X25519::dh(&mask, &pubkey).unwrap().as_slice().try_into().unwrap()
    }

    fn random_pubkey() -> [u8; 32] {
        public_key::<RustCrypto>(&generate_privkey::<RustCrypto>())
    }

    fn cred(trezor_static_pubkey: [u8; 32], key: u8, credential: &[u8]) -> PairingCredential {
        PairingCredential {
            trezor_static_pubkey,
            host_static_privkey: [key; 32],
            credential: credential.to_vec(),
        }
    }

    #[test]
    fn test_credential_list() {
        let trezor_pubkey = random_pubkey();
        let ephemeral = random_pubkey();
        let masked = masked_pubkey(&trezor_pubkey, &ephemeral);

        let credentials = [
            // A credential that was revoked, before the device was paired again.
            cred(trezor_pubkey, 3, &[7, 8, 9]),
            cred(random_pubkey(), 1, &[1, 2, 3]),
            cred(trezor_pubkey, 2, &[4, 5, 6]),
        ];
        let mut dest = [0u8; PRIVKEY_LEN + MAX_CREDENTIAL_LEN];

        let mut store = CredentialList::new(&credentials);
        assert_eq!(store.local_static_privkey(), None);
        let found = store.lookup(&ephemeral, &masked, &mut dest);
        assert_eq!(found.local_static_privkey, &[2u8; 32]);
        // ThpHandshakeCompletionReqNoisePayload { host_pairing_credential: [4, 5, 6] }
        assert_eq!(found.auth_credential, &[0x0a, 0x03, 4, 5, 6]);
        assert_eq!(store.local_static_privkey(), Some(&[2u8; 32]));

        // No match, a new key is used each time.
        let mut store = CredentialList::new(&credentials[1..2]);
        let found = store.lookup(&ephemeral, &masked, &mut dest);
        assert!(found.auth_credential.is_empty());
        let key = *found.local_static_privkey;
        assert_ne!(key, [1u8; 32]);
        assert_eq!(store.local_static_privkey(), Some(&key));
        store.lookup(&ephemeral, &masked, &mut dest);
        assert_ne!(store.local_static_privkey(), Some(&key));

        // The payload has to fit in MAX_CREDENTIAL_LEN bytes, a longer credential is skipped.
        let credentials = [cred(trezor_pubkey, 2, &[0; MAX_CREDENTIAL_LEN - 2])];
        let found = CredentialList::new(&credentials).lookup(&ephemeral, &masked, &mut dest);
        assert_eq!(found.auth_credential.len(), MAX_CREDENTIAL_LEN);
        let credentials = [cred(trezor_pubkey, 2, &[0; MAX_CREDENTIAL_LEN - 1])];
        let mut store = CredentialList::new(&credentials);
        let found = store.lookup(&ephemeral, &masked, &mut dest);
        assert!(found.auth_credential.is_empty());
        assert_ne!(found.local_static_privkey, &[2u8; 32]);
    }
}
