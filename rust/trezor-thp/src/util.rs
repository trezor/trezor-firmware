use crate::{
    Backend, Error,
    channel::{DH, Hash, PRIVKEY_LEN, PUBKEY_LEN, U8Array},
    error::Result,
};

pub(crate) fn prepare_zeroed<const C: usize>(buf: &mut heapless::Vec<u8, C>) {
    buf.clear();
    buf.resize(buf.capacity(), 0u8).unwrap();
}

// Ord::max is not (yet) const.
pub(crate) const fn max(lhs: usize, rhs: usize) -> usize {
    if lhs > rhs { lhs } else { rhs }
}

/// Length of SHA-256 digest.
pub(crate) const SHA256_LEN: usize = 32;

/// X25519 scalar multiplication of an arbitrary point.
pub(crate) fn x25519<B: Backend>(
    privkey: &[u8; PRIVKEY_LEN],
    point: &[u8; PUBKEY_LEN],
) -> Result<[u8; 32]> {
    let key = <<B::DH as DH>::Key as U8Array>::from_slice(privkey);
    let point = <<B::DH as DH>::Pubkey as U8Array>::from_slice(point);
    let output = <B::DH as DH>::dh(&key, &point).map_err(|()| Error::crypto_error())?;
    Ok(to_array(output.as_slice()))
}

/// Hash of the concatenation of `parts`. Panics unless the digest has `N` bytes.
pub(crate) fn hash<H: Hash, const N: usize>(parts: &[&[u8]]) -> [u8; N] {
    let mut hash = H::default();
    for part in parts {
        hash.input(part);
    }
    to_array(hash.result().as_slice())
}

/// SHA-256 of the concatenation of `parts`.
pub(crate) fn sha256<B: Backend>(parts: &[&[u8]]) -> [u8; SHA256_LEN] {
    hash::<B::Hash, SHA256_LEN>(parts)
}

/// Copy `slice` to an array. Panics unless the slice has `N` bytes.
pub(crate) fn to_array<const N: usize>(slice: &[u8]) -> [u8; N] {
    let mut array = [0u8; N];
    array.copy_from_slice(slice);
    array
}
