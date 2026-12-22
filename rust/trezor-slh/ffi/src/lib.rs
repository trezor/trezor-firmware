//! The hash primitives of the firmware image, for trezor-slh's
//! `extern-primitives` (see Cargo.toml): the C functions of
//! core/embed/sec/slh/slh_rust_prims.c behind safe signatures. The arrays
//! are passed as pointers to exactly their sizes, which the C reads and
//! writes and keeps nothing of.

#![no_std]

unsafe extern "C" {
    /// SHA-256 compression of `block` into `state` (trezor-crypto's
    /// sha256_Transform).
    #[link_name = "slh_prim_sha256_compress"]
    pub safe fn sha256_compress(state: &mut [u32; 8], block: &[u8; 64]);
    /// BLAKE2b compression: `t` bytes so far including this block, `last`
    /// (0 or 1) for the final one (trezor-crypto's blake2b).
    #[link_name = "slh_prim_blake2b_compress"]
    pub safe fn blake2b_compress(h: &mut [u64; 8], block: &[u8; 128], t: u64, last: u32);
    /// BLAKE2s compression, as above (trezor-crypto's blake2s).
    #[link_name = "slh_prim_blake2s_compress"]
    pub safe fn blake2s_compress(h: &mut [u32; 8], block: &[u8; 64], t: u64, last: u32);
    /// Keccak-f[1600] on 25 little-endian lanes (the C signer's, ML-DSA's
    /// where the image links it).
    #[link_name = "slh_keccak_f1600"]
    pub safe fn keccak_f1600(state: &mut [u64; 25]);
    fn slh_prim_hmac_sha256(
        key: *const u8,
        key_len: usize,
        a: *const u8,
        a_len: usize,
        b: *const u8,
        b_len: usize,
        c: *const u8,
        c_len: usize,
        out: *mut u8,
    );
}

/// HMAC-SHA-256 of the concatenated parts under key (trezor-crypto's);
/// false for more than three parts (the caller's own then).
pub fn hmac_sha256(key: &[u8], parts: &[&[u8]], out: &mut [u8; 32]) -> bool {
    if parts.len() > 3 {
        return false;
    }
    let part = |i: usize| parts.get(i).copied().unwrap_or(&[]);
    let (a, b, c) = (part(0), part(1), part(2));
    // SAFETY: each pointer with its slice's length; out is 32 bytes; the C
    // reads them during the call only.
    unsafe {
        slh_prim_hmac_sha256(
            key.as_ptr(),
            key.len(),
            a.as_ptr(),
            a.len(),
            b.as_ptr(),
            b.len(),
            c.as_ptr(),
            c.len(),
            out.as_mut_ptr(),
        );
    }
    true
}
