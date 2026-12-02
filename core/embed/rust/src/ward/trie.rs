//! WARD verifier using the firmware SHA-256 implementation.

use crypto::sha256::{Sha256 as Sha256Hasher, Sha256Ctx};
use trezor_ward::trie::{Error, HashFn, Proof, Root};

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

pub type Key = [u8; 32];

pub fn lookup(root: &Digest, key: &Key, proof: &[u8]) -> Result<Option<Digest>, Error> {
    let proof = Proof::parse(proof)?;
    let root = Root::<Sha256>::trusted(*root);
    Ok(root.get(key, &proof)?.map(|entry| *entry.digest()))
}
