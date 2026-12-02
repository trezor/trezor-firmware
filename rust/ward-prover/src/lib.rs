//! One prover per WebAssembly instance, and the verifier of the same crate. The host writes a
//! 32-byte key and optionally its 32-byte value digest to the input area between calls.
//! Output stays valid until the next call that produces a root or proof.
//!
//! The verifier calls (`verify_*`, `value_digest`, `empty_root`) hold no tree: they read a
//! trusted root (`root_ptr`), the key, the value digest and a proof or value written to
//! `input_ptr`, and return the length of their output, or minus the length of an error message
//! left in the output instead.

use std::cell::RefCell;
use trezor_ward::trie::{Entry, Error, Hashable, Proof, Root, Sha256, Tree};

type Digest = [u8; 32];

#[derive(Clone, Copy)]
struct Committed(Digest);

impl Hashable<Sha256> for Committed {
    fn digest(&self) -> Digest {
        self.0
    }
}

#[derive(Default)]
struct Prover {
    key: Digest,
    commit: Digest,
    root: Digest,
    input: Vec<u8>,
    tree: Tree<Digest, Committed, Sha256>,
    output: Vec<u8>,
}

thread_local! {
    static PROVER: RefCell<Prover> = RefCell::default();
}

#[unsafe(no_mangle)]
pub extern "C" fn key_ptr() -> *mut u8 {
    PROVER.with_borrow_mut(|p| p.key.as_mut_ptr())
}

#[unsafe(no_mangle)]
pub extern "C" fn commit_ptr() -> *mut u8 {
    PROVER.with_borrow_mut(|p| p.commit.as_mut_ptr())
}

#[unsafe(no_mangle)]
pub extern "C" fn output_ptr() -> *const u8 {
    PROVER.with_borrow(|p| p.output.as_ptr())
}

#[unsafe(no_mangle)]
pub extern "C" fn set() {
    PROVER.with_borrow_mut(|p| {
        p.tree.set(p.key, Committed(p.commit));
    });
}

#[unsafe(no_mangle)]
pub extern "C" fn remove() {
    PROVER.with_borrow_mut(|p| {
        p.tree.remove(&p.key);
    });
}

#[unsafe(no_mangle)]
pub extern "C" fn root() -> usize {
    PROVER.with_borrow_mut(|p| {
        p.output = p.tree.root().to_vec();
        p.output.len()
    })
}

#[unsafe(no_mangle)]
pub extern "C" fn rebuild_root() -> usize {
    PROVER.with_borrow_mut(|p| {
        let rebuilt = Tree::<_, _, Sha256>::from_entries(p.tree.iter().map(|(k, v)| (*k, *v)));
        p.output = rebuilt.root().to_vec();
        p.output.len()
    })
}

#[unsafe(no_mangle)]
pub extern "C" fn prove() -> usize {
    PROVER.with_borrow_mut(|p| {
        p.output = p.tree.prove(&p.key).into_bytes();
        p.output.len()
    })
}

#[unsafe(no_mangle)]
pub extern "C" fn root_ptr() -> *mut u8 {
    PROVER.with_borrow_mut(|p| p.root.as_mut_ptr())
}

/// The input area for a proof or a value of `len` bytes; valid until the next call to it.
#[unsafe(no_mangle)]
pub extern "C" fn input_ptr(len: usize) -> *mut u8 {
    PROVER.with_borrow_mut(|p| {
        p.input.clear();
        p.input.resize(len, 0);
        p.input.as_mut_ptr()
    })
}

/// Leave `result` in the output: its bytes and their length, or the error's message and minus
/// its length.
fn finish(p: &mut Prover, result: Result<Vec<u8>, &str>) -> isize {
    match result {
        Ok(bytes) => {
            p.output = bytes;
            isize::try_from(p.output.len()).unwrap_or(isize::MAX)
        }
        Err(message) => {
            p.output = message.as_bytes().to_vec();
            -isize::try_from(p.output.len()).unwrap_or(isize::MAX)
        }
    }
}

fn message(error: Error) -> &'static str {
    match error {
        Error::Length => "proof has an invalid length",
        Error::Shape => "proof is not a root-to-leaf path",
        Error::OffPath => "proof is not the key's lookup path",
        Error::RootMismatch => "proof does not fold to the root",
        Error::ValueMismatch => "value does not match the proof",
        Error::OutOfOrder => "proof is not of the next entry in key order",
    }
}

/// Run `f` over the trusted root, the key and the proof in the input area.
fn with_proof(
    f: impl FnOnce(
        &mut Prover,
        &mut Root<Sha256>,
        &Proof<&[u8], Digest, Sha256>,
    ) -> Result<Vec<u8>, &'static str>,
) -> isize {
    PROVER.with_borrow_mut(|p| {
        let bytes = std::mem::take(&mut p.input);
        let mut root = Root::<Sha256>::trusted(p.root);
        let result = match Proof::<&[u8], Digest, Sha256>::parse(&bytes) {
            Ok(proof) => f(p, &mut root, &proof),
            Err(e) => Err(message(e)),
        };
        p.input = bytes;
        finish(p, result)
    })
}

/// Look the key up in the tree with the trusted root: the value digest if it is present, no
/// bytes if it is proven absent.
#[unsafe(no_mangle)]
pub extern "C" fn verify_get() -> isize {
    with_proof(|p, root, proof| match root.get(&p.key, proof) {
        Ok(Some(entry)) => Ok(entry.digest().to_vec()),
        Ok(None) => Ok(Vec::new()),
        Err(e) => Err(message(e)),
    })
}

/// The root after inserting the key with the value digest; the proof must show it absent.
#[unsafe(no_mangle)]
pub extern "C" fn verify_insert() -> isize {
    with_proof(|p, root, proof| {
        let commit = Committed(p.commit);
        match root.entry(&p.key, proof).map_err(message)? {
            Entry::Vacant(entry) => entry.insert(&commit),
            Entry::Occupied(_) => return Err("key is present"),
        }
        Ok(root.digest().to_vec())
    })
}

/// The root after replacing the key's value digest; the proof must show the key present.
#[unsafe(no_mangle)]
pub extern "C" fn verify_replace() -> isize {
    with_proof(|p, root, proof| {
        let commit = Committed(p.commit);
        match root.entry(&p.key, proof).map_err(message)? {
            Entry::Occupied(entry) => entry.replace(&commit),
            Entry::Vacant(_) => return Err("key is absent"),
        }
        Ok(root.digest().to_vec())
    })
}

/// The root after removing the key; the proof must show the key present.
#[unsafe(no_mangle)]
pub extern "C" fn verify_remove() -> isize {
    with_proof(|p, root, proof| {
        match root.entry(&p.key, proof).map_err(message)? {
            Entry::Occupied(entry) => entry.remove(),
            Entry::Vacant(_) => return Err("key is absent"),
        }
        Ok(root.digest().to_vec())
    })
}

/// The digest of the value in the input area: `H(0x03 || bytes)`.
#[unsafe(no_mangle)]
pub extern "C" fn value_digest() -> isize {
    PROVER.with_borrow_mut(|p| {
        let digest = Hashable::<Sha256>::digest(p.input.as_slice());
        finish(p, Ok(digest.to_vec()))
    })
}

/// The root of the empty map: `H(0x02)`.
#[unsafe(no_mangle)]
pub extern "C" fn empty_root() -> isize {
    PROVER.with_borrow_mut(|p| finish(p, Ok(Root::<Sha256>::empty().digest().to_vec())))
}
