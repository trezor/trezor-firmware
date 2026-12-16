//! Code entry pairing method, see `CodeEntry` in the bridge.

use trezor_thp::{
    channel::HANDSHAKE_HASH_LEN,
    pairing::code_entry::{self, CHALLENGE_LEN},
};

use crate::{Error, RustCrypto, ffi};

pub(crate) struct CodeEntry(code_entry::CodeEntry<RustCrypto>);

impl CodeEntry {
    pub(crate) fn create(
        handshake_hash: &[u8; HANDSHAKE_HASH_LEN],
        commitment: &[u8],
    ) -> Result<Box<Self>, Error> {
        let code_entry = code_entry::CodeEntry::new(handshake_hash, commitment)?;
        Ok(Box::new(Self(code_entry)))
    }

    pub(crate) fn challenge(&self) -> [u8; CHALLENGE_LEN] {
        *self.0.challenge()
    }

    pub(crate) fn set_cpace_trezor_public_key(&mut self, public_key: &[u8]) -> Result<(), Error> {
        Ok(self.0.set_cpace_trezor_public_key(public_key)?)
    }

    pub(crate) fn cpace_host_tag(&mut self, code: u32) -> Result<ffi::CpaceHostTag, Error> {
        let tag = self.0.cpace_host_tag(code)?;
        Ok(ffi::CpaceHostTag {
            cpace_host_public_key: tag.cpace_host_public_key,
            tag: tag.tag,
        })
    }

    pub(crate) fn verify_secret(&self, secret: &[u8]) -> Result<(), Error> {
        Ok(self.0.verify_secret(secret)?)
    }
}
