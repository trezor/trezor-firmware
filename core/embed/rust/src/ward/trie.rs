//! WARD verifier using the firmware SHA-256 implementation.

use crypto::sha256::{Sha256 as Sha256Hasher, Sha256Ctx};
use trezor_ward::trie::{Entry, Error, HashFn, Hashable, Proof, Root};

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

struct Committed<'a>(&'a Digest);

impl Hashable<Sha256> for Committed<'_> {
    fn digest(&self) -> Digest {
        *self.0
    }
}

pub fn set(
    root: &Digest,
    key: &Key,
    proof: &[u8],
    commit: &Digest,
    present: bool,
) -> Result<Digest, Error> {
    let proof = Proof::parse(proof)?;
    let mut root = Root::<Sha256>::trusted(*root);
    match root.entry(key, &proof)? {
        Entry::Occupied(entry) if present => entry.replace(&Committed(commit)),
        Entry::Vacant(entry) if !present => entry.insert(&Committed(commit)),
        _ => return Err(Error::ValueMismatch),
    }
    Ok(*root.digest())
}

pub fn remove(root: &Digest, key: &Key, proof: &[u8]) -> Result<Digest, Error> {
    let proof = Proof::parse(proof)?;
    let mut root = Root::<Sha256>::trusted(*root);
    match root.entry(key, &proof)? {
        Entry::Occupied(entry) => entry.remove(),
        Entry::Vacant(_) => return Err(Error::ValueMismatch),
    }
    Ok(*root.digest())
}
