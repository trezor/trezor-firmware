//! Lookup of the pairing credential for the handshake.

use trezor_thp::{
    channel::PRIVKEY_LEN,
    credential::{self, CredentialStore, FoundCredential},
};

use crate::{RustCrypto, ffi};

/// Encode `credential` in the `host_pairing_credential` field of
/// `ThpHandshakeCompletionReqNoisePayload` into `dest`. Returns the length of the message, or
/// `None` if it does not fit.
fn encode_noise_payload(credential: &[u8], dest: &mut [u8]) -> Option<usize> {
    // Field 1, wire type 2 (length-delimited), the length as a varint.
    let mut encoded = vec![(1 << 3) | 2];
    let mut len = credential.len();
    while len >= 0x80 {
        encoded.push((len as u8) | 0x80);
        len >>= 7;
    }
    encoded.push(len as u8);
    encoded.extend_from_slice(credential);
    dest.get_mut(..encoded.len())?.copy_from_slice(&encoded);
    Some(encoded.len())
}

/// [`CredentialStore`] that looks up a matching credential in a slice. When no credential
/// matches, a new random static key is used.
///
/// When several credentials match, the last one is used. A device keeps its static key when it
/// revokes credentials, so a credential that was appended after pairing again takes precedence
/// over the revoked one.
///
/// The key used in the handshake is stored in `local_static_privkey`. Pass the list by mutable
/// reference to keep access to it.
pub(crate) struct CredentialList<'a> {
    credentials: &'a [ffi::Credential],
    pub(crate) local_static_privkey: Option<[u8; PRIVKEY_LEN]>,
}

impl<'a> CredentialList<'a> {
    pub(crate) fn new(credentials: &'a [ffi::Credential]) -> Self {
        Self {
            credentials,
            local_static_privkey: None,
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
        let (key_dest, payload_dest) = dest.split_at_mut(PRIVKEY_LEN);

        let mut found = None;
        for (i, c) in self.credentials.iter().enumerate().rev() {
            if !credential::credential_matches::<RustCrypto>(
                &c.trezor_static_pubkey,
                ephemeral_pubkey,
                masked_static_pubkey,
            ) {
                continue;
            }
            match encode_noise_payload(&c.credential, payload_dest) {
                Some(len) => {
                    log::debug!("Using credential #{i}.");
                    found = Some((c.host_static_privkey, len));
                    break;
                }
                None => log::warn!("Credential #{i} is too long, ignoring."),
            }
        }
        let (privkey, payload_len) = found.unwrap_or_else(|| {
            log::debug!("No matching credential found, using a new key.");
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

#[cfg(test)]
mod test {
    use super::*;
    use trezor_noise_rust_crypto::{Sha256, X25519};
    use trezor_thp::{
        channel::{DH, Hash, MAX_CREDENTIAL_LEN, U8Array},
        credential::{generate_privkey, public_key},
    };

    /// Masked static public key that the device sends in the handshake.
    fn masked_pubkey(trezor_static_pubkey: &[u8; 32], ephemeral_pubkey: &[u8; 32]) -> [u8; 32] {
        let mut hash = Sha256::default();
        hash.input(trezor_static_pubkey);
        hash.input(ephemeral_pubkey);
        let mask = <X25519 as DH>::Key::from_slice(hash.result().as_slice());
        let pubkey = <X25519 as DH>::Pubkey::from_slice(trezor_static_pubkey);
        X25519::dh(&mask, &pubkey)
            .unwrap()
            .as_slice()
            .try_into()
            .unwrap()
    }

    fn random_pubkey() -> [u8; 32] {
        public_key::<RustCrypto>(&generate_privkey::<RustCrypto>())
    }

    fn cred(trezor_static_pubkey: [u8; 32], key: u8, credential: &[u8]) -> ffi::Credential {
        ffi::Credential {
            trezor_static_pubkey,
            host_static_privkey: [key; 32],
            credential: credential.to_vec(),
        }
    }

    #[test]
    fn test_encode_noise_payload() {
        let mut dest = [0u8; 300];
        assert_eq!(encode_noise_payload(&[], &mut dest), Some(2));
        assert_eq!(dest[..2], [0x0a, 0]);
        assert_eq!(encode_noise_payload(&[0x55; 200], &mut dest), Some(203));
        assert_eq!(dest[..4], [0x0a, 0xc8, 0x01, 0x55]);
        assert_eq!(encode_noise_payload(&[0; 3], &mut dest[..4]), None);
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

        let mut list = CredentialList::new(&credentials);
        let found = (&mut list).lookup(&ephemeral, &masked, &mut dest);
        assert_eq!(found.local_static_privkey, &[2u8; 32]);
        assert_eq!(found.auth_credential, &[0x0a, 0x03, 4, 5, 6]);
        assert_eq!(list.local_static_privkey, Some([2u8; 32]));

        // No match, a new key is used.
        let mut list = CredentialList::new(&credentials[1..2]);
        let found = (&mut list).lookup(&ephemeral, &masked, &mut dest);
        assert!(found.auth_credential.is_empty());
        let key = *found.local_static_privkey;
        assert_ne!(key, [1u8; 32]);
        assert_eq!(list.local_static_privkey, Some(key));

        // A credential whose payload does not fit is skipped.
        let credentials = [
            cred(trezor_pubkey, 2, &[0; MAX_CREDENTIAL_LEN - 2]),
            cred(trezor_pubkey, 3, &[0; MAX_CREDENTIAL_LEN - 1]),
        ];
        let mut list = CredentialList::new(&credentials);
        let found = (&mut list).lookup(&ephemeral, &masked, &mut dest);
        assert_eq!(found.local_static_privkey, &[2u8; 32]);
        assert_eq!(found.auth_credential.len(), MAX_CREDENTIAL_LEN);
    }
}
