use core::marker::PhantomData;

use crate::{
    Backend,
    channel::{DH, PRIVKEY_LEN, PUBKEY_LEN, PairingState, U8Array},
    util::{sha256, to_array, x25519},
};

/// Static key and credential of the host for the handshake, see [`CredentialStore::lookup`].
pub struct FoundCredential<'a> {
    /// Static private key of the host.
    pub local_static_privkey: &'a [u8; PRIVKEY_LEN],
    /// Payload of the handshake completion request, sent as it is: the pairing credential in the
    /// `host_pairing_credential` field of `ThpHandshakeCompletionReqNoisePayload`, encoded using
    /// protobuf. Empty if there is no credential.
    pub auth_credential: &'a [u8],
}

/// Host-side credential store, provides the host's static key and credential for the handshake.
/// Basically a set of (`remote_static_pubkey`, `local_static_privkey`, `auth_credential`).
///
/// To find out which key was used in the handshake, e.g. to request a credential for it, also
/// implement the trait for a mutable reference to the store, pass the reference and ask the
/// store after the handshake, see [`RandomKeyStore`].
pub trait CredentialStore {
    /// Find a record such that `remote_static_pubkey` satisfies
    /// `masked_static_pubkey == X25519(SHA-256(remote_static_pubkey || ephemeral_pubkey), remote_static_pubkey)`,
    /// see [`credential_matches`].
    ///
    /// Write `local_static_privkey` of the record and its credential to `dest` and return
    /// the written subslices. `dest` has room for the key and [`MAX_CREDENTIAL_LEN`](crate::channel::MAX_CREDENTIAL_LEN)
    /// bytes of the encoded credential. If no record matches, return a static key with empty
    /// `auth_credential`, e.g. a new random one.
    fn lookup<'a>(
        &mut self,
        ephemeral_pubkey: &[u8],
        masked_static_pubkey: &[u8],
        dest: &'a mut [u8],
    ) -> FoundCredential<'a>;
}

/// Generate a random static private key for the host.
pub fn generate_privkey<B: Backend>() -> [u8; PRIVKEY_LEN] {
    let mut privkey = [0u8; PRIVKEY_LEN];
    B::random_bytes(&mut privkey);
    privkey
}

/// Compute the public key corresponding to a static private key.
///
/// Use it to fill `host_static_public_key` in `ThpCredentialRequest`.
pub fn public_key<B: Backend>(privkey: &[u8; PRIVKEY_LEN]) -> [u8; PUBKEY_LEN] {
    let key = <<B::DH as DH>::Key as U8Array>::from_slice(privkey);
    to_array(<B::DH as DH>::pubkey(&key).as_slice())
}

/// Check whether a credential was issued by the Trezor that sent its masked static public key
/// during the handshake. See [`CredentialStore::lookup`].
pub fn credential_matches<B: Backend>(
    trezor_static_pubkey: &[u8; PUBKEY_LEN],
    trezor_ephemeral_pubkey: &[u8],
    trezor_masked_static_pubkey: &[u8],
) -> bool {
    let mask = sha256::<B>(&[trezor_static_pubkey, trezor_ephemeral_pubkey]);
    x25519::<B>(&mask, trezor_static_pubkey)
        .is_ok_and(|masked| masked.as_slice() == trezor_masked_static_pubkey)
}

/// Credential store without credentials, uses a new random static key in each handshake.
///
/// Pass it by mutable reference to keep access to [`RandomKeyStore::local_static_privkey`].
pub struct RandomKeyStore<B> {
    local_static_privkey: Option<[u8; PRIVKEY_LEN]>,
    _backend: PhantomData<B>,
}

impl<B: Backend> RandomKeyStore<B> {
    pub fn new() -> Self {
        Self {
            local_static_privkey: None,
            _backend: PhantomData,
        }
    }

    /// Static private key of the host generated for the last handshake.
    pub fn local_static_privkey(&self) -> Option<&[u8; PRIVKEY_LEN]> {
        self.local_static_privkey.as_ref()
    }
}

impl<B: Backend> Default for RandomKeyStore<B> {
    fn default() -> Self {
        Self::new()
    }
}

impl<B: Backend> CredentialStore for RandomKeyStore<B> {
    fn lookup<'a>(
        &mut self,
        _ephemeral_pubkey: &[u8],
        _masked_static_pubkey: &[u8],
        dest: &'a mut [u8],
    ) -> FoundCredential<'a> {
        let privkey = generate_privkey::<B>();
        self.local_static_privkey = Some(privkey);
        let (key_dest, credential_dest) = dest.split_at_mut(PRIVKEY_LEN);
        key_dest.copy_from_slice(&privkey);
        let key_dest: &'a [u8] = key_dest;
        FoundCredential {
            local_static_privkey: key_dest.try_into().unwrap(),
            auth_credential: &credential_dest[..0],
        }
    }
}

impl<B: Backend> CredentialStore for &mut RandomKeyStore<B> {
    fn lookup<'a>(
        &mut self,
        ephemeral_pubkey: &[u8],
        masked_static_pubkey: &[u8],
        dest: &'a mut [u8],
    ) -> FoundCredential<'a> {
        (**self).lookup(ephemeral_pubkey, masked_static_pubkey, dest)
    }
}

/// Device-side credential handling.
pub trait CredentialVerifier {
    /// Validate given protobuf-encoded credential.
    fn verify(&self, remote_static_pubkey: &[u8], credential: &[u8]) -> PairingState;
}

#[cfg(test)]
pub(crate) mod test {
    use super::*;
    use crate::channel::test::RustCrypto;

    /// Masked static public key as sent by the device, see `noise.rs`.
    pub(crate) fn masked_pubkey(
        trezor_static_pubkey: &[u8; 32],
        ephemeral_pubkey: &[u8; 32],
    ) -> [u8; 32] {
        let mask = sha256::<RustCrypto>(&[trezor_static_pubkey, ephemeral_pubkey]);
        x25519::<RustCrypto>(&mask, trezor_static_pubkey).unwrap()
    }

    #[test]
    fn test_public_key() {
        // RFC 7748, section 6.1
        let privkey: [u8; 32] =
            hex::decode("77076d0a7318a57d3c16c17251b26645df4c2f87ebc0992ab177fba51db92c2a")
                .unwrap()
                .try_into()
                .unwrap();
        assert_eq!(
            hex::encode(public_key::<RustCrypto>(&privkey)),
            "8520f0098930a754748b7ddcb43ef75a0dbf3a0d26381af4eba4a98eaa9b4e6a"
        );
    }

    #[test]
    fn test_credential_matches() {
        let trezor_pubkey = public_key::<RustCrypto>(&generate_privkey::<RustCrypto>());
        let ephemeral = public_key::<RustCrypto>(&generate_privkey::<RustCrypto>());
        let masked = masked_pubkey(&trezor_pubkey, &ephemeral);
        let other_pubkey = public_key::<RustCrypto>(&generate_privkey::<RustCrypto>());
        assert!(credential_matches::<RustCrypto>(
            &trezor_pubkey,
            &ephemeral,
            &masked
        ));
        assert!(!credential_matches::<RustCrypto>(
            &other_pubkey,
            &ephemeral,
            &masked
        ));
    }

    #[test]
    fn test_random_key_store() {
        let mut store = RandomKeyStore::<RustCrypto>::new();
        assert_eq!(store.local_static_privkey(), None);
        let mut dest = [0u8; PRIVKEY_LEN + crate::channel::MAX_CREDENTIAL_LEN];
        let found = store.lookup(&[], &[], &mut dest);
        assert!(found.auth_credential.is_empty());
        let key = *found.local_static_privkey;
        assert_eq!(store.local_static_privkey(), Some(&key));
        store.lookup(&[], &[], &mut dest);
        assert_ne!(store.local_static_privkey(), Some(&key));
    }
}
