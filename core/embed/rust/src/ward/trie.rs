//! WARD verifier using the firmware SHA-256 implementation.

use crypto::sha256::{Sha256 as Sha256Hasher, Sha256Ctx};
use trezor_ward::trie::HashFn;

pub enum Sha256 {}

impl HashFn for Sha256 {
    type Output = Digest;

    fn digest(parts: &[&[u8]]) -> Digest {
        let mut ctx = Sha256Ctx::default();
        let mut sha = Sha256Hasher::new(&mut ctx);
        for part in parts {
            sha.update(part);
        }
        sha.finalize()
    }
}

pub type Digest = [u8; 32];
