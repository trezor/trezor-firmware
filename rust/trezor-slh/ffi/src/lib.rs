//! The hash primitives of the firmware image, for trezor-slh's
//! `extern-primitives` (see Cargo.toml), behind safe signatures; the one
//! place with `unsafe`. The image defines the functions:
//! - trezor-crypto's streaming SHA-256 (sha256_Init, _Init_ex, _Update,
//!   _Final, sha256_Raw), HMAC-SHA-256 (hmac_sha256_Init, _Update, _Final)
//!   and memzero, called as they are: [`Sha256Ctx`] and [`HmacSha256Ctx`]
//!   are its contexts (core/embed/sec/slh/slh_rust_prims.c asserts their
//!   layout), so the crate keeps no buffering or padding code of its own;
//! - the compressions of slh_rust_prims.c (SHA-256, BLAKE2) and the image's
//!   Keccak-f\[1600\] (core/embed/sec/slh/slh_keccak.c).
//!
//! The C reads and writes exactly the sizes passed and keeps nothing.

#![no_std]

use core::ffi::c_void;
use core::mem::MaybeUninit;

/// trezor-crypto's SHA256_CTX (sha2.h): the state, the bits hashed, the
/// buffered block.
#[repr(C)]
#[derive(Clone)]
pub struct Sha256Ctx {
    state: [u32; 8],
    bitcount: u64,
    buffer: [u32; 16],
}

/// trezor-crypto's HMAC_SHA256_CTX (hmac.h).
#[repr(C)]
struct HmacSha256Ctx {
    o_key_pad: [u8; 64],
    ctx: Sha256Ctx,
}

// As slh_rust_prims.c asserts of the C's.
const _: () = assert!(size_of::<Sha256Ctx>() == 104 && size_of::<HmacSha256Ctx>() == 168);

unsafe extern "C" {
    fn sha256_Init(ctx: *mut Sha256Ctx);
    fn sha256_Init_ex(ctx: *mut Sha256Ctx, state: *const u32, bitcount: u64);
    fn sha256_Update(ctx: *mut Sha256Ctx, data: *const u8, len: usize);
    fn sha256_Final(ctx: *mut Sha256Ctx, digest: *mut u8);
    fn sha256_Raw(data: *const u8, len: usize, digest: *mut u8);
    fn hmac_sha256_Init(ctx: *mut HmacSha256Ctx, key: *const u8, key_len: u32);
    fn hmac_sha256_Update(ctx: *mut HmacSha256Ctx, msg: *const u8, msg_len: u32);
    fn hmac_sha256_Final(ctx: *mut HmacSha256Ctx, hmac: *mut u8);
    #[link_name = "memzero"]
    fn c_memzero(p: *mut c_void, len: usize);
}

impl Sha256Ctx {
    /// All zero: a placeholder that is never hashed with (the value of an
    /// inactive session's field), available in constants.
    pub const ZERO: Self = Self {
        state: [0; 8],
        bitcount: 0,
        buffer: [0; 16],
    };

    /// A fresh hash (sha256_Init).
    #[inline]
    #[allow(clippy::new_without_default)]
    pub fn new() -> Self {
        let mut c = MaybeUninit::<Self>::uninit();
        // SAFETY: sha256_Init writes every field of the context (the
        // state, the buffer, the bit count; the struct has no padding).
        unsafe {
            sha256_Init(c.as_mut_ptr());
            c.assume_init()
        }
    }

    /// A hash whose first `bytes` bytes (a multiple of 64) are already
    /// compressed into `state` (sha256_Init_ex).
    #[inline]
    pub fn from_midstate(state: &[u32; 8], bytes: u64) -> Self {
        let mut c = MaybeUninit::<Self>::uninit();
        // SAFETY: sha256_Init_ex reads the 8 state words and writes every
        // field of the context.
        unsafe {
            sha256_Init_ex(c.as_mut_ptr(), state.as_ptr(), bytes.wrapping_mul(8));
            c.assume_init()
        }
    }

    /// Absorbs `data` (sha256_Update).
    #[inline]
    pub fn update(&mut self, data: &[u8]) {
        // SAFETY: the context is initialized; data with its length.
        unsafe { sha256_Update(self, data.as_ptr(), data.len()) }
    }

    /// Bytes absorbed so far (the context's bit count, in bytes).
    #[inline]
    pub fn absorbed(&self) -> u64 {
        self.bitcount / 8
    }

    /// Pads and writes the digest (sha256_Final); the context is zeroed.
    #[inline]
    pub fn finalize(&mut self, out: &mut [u8; 32]) {
        // SAFETY: the context is initialized; out is 32 bytes.
        unsafe { sha256_Final(self, out.as_mut_ptr()) }
    }

    /// SHA-256 of `data` (sha256_Raw).
    #[inline]
    pub fn digest(data: &[u8]) -> [u8; 32] {
        let mut out = MaybeUninit::<[u8; 32]>::uninit();
        // SAFETY: data with its length; sha256_Raw writes the 32 bytes.
        unsafe {
            sha256_Raw(data.as_ptr(), data.len(), out.as_mut_ptr().cast());
            out.assume_init()
        }
    }

    /// Zeroes the context (memzero).
    #[inline]
    pub fn wipe(&mut self) {
        // SAFETY: the context's own bytes; all-zero is a valid context.
        unsafe { c_memzero((self as *mut Self).cast(), size_of::<Self>()) }
    }
}

/// HMAC-SHA-256 of the concatenated parts under key (hmac_sha256_Init,
/// _Update, _Final; the context is zeroed by the last).
#[inline]
pub fn hmac_sha256(key: &[u8], parts: &[&[u8]], out: &mut [u8; 32]) {
    let mut c = MaybeUninit::<HmacSha256Ctx>::uninit();
    // SAFETY: hmac_sha256_Init writes the whole context (the outer pad and
    // the inner hash); each pointer with its slice's length; out is 32
    // bytes.
    unsafe {
        hmac_sha256_Init(c.as_mut_ptr(), key.as_ptr(), key.len() as u32);
        for p in parts {
            hmac_sha256_Update(c.as_mut_ptr(), p.as_ptr(), p.len() as u32);
        }
        hmac_sha256_Final(c.as_mut_ptr(), out.as_mut_ptr());
    }
}

/// Zeroes `b` in a way the optimizer keeps (memzero).
#[inline]
pub fn memzero(b: &mut [u8]) {
    // SAFETY: the slice's own bytes.
    unsafe { c_memzero(b.as_mut_ptr().cast(), b.len()) }
}

/// [`memzero`] for 32-bit words.
#[inline]
pub fn memzero32(b: &mut [u32]) {
    // SAFETY: the slice's own bytes; zero is a valid u32.
    unsafe { c_memzero(b.as_mut_ptr().cast(), size_of_val(b)) }
}

/// [`memzero`] for 64-bit words.
#[inline]
pub fn memzero64(b: &mut [u64]) {
    // SAFETY: the slice's own bytes; zero is a valid u64.
    unsafe { c_memzero(b.as_mut_ptr().cast(), size_of_val(b)) }
}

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
    /// Keccak-f[1600] on 25 little-endian lanes (the image's: ML-DSA's
    /// where it is linked).
    #[link_name = "slh_keccak_f1600"]
    pub safe fn keccak_f1600(state: &mut [u64; 25]);
    /// Keccak-256 of PK.seed (20 bytes) || ADRSc (22) || `inlen` (20, 24 or
    /// 40) bytes of `input`, its first 20 bytes into `out`: leanSPHINCS-160's
    /// one-block F, H and WOTS+C hashes on the image's Thumb-2 Keccak
    /// (slh_keccak_xkcp.c; device builds unless SLH_KECCAK_NATIVE_THASH=0).
    #[link_name = "slh_keccak_bi_thash_20"]
    fn c_keccak_bi_thash_20(
        out: *mut u8,
        seed: *const u8,
        adrs: *const u8,
        input: *const u8,
        inlen: usize,
    );
}

/// [`c_keccak_bi_thash_20`] on checked lengths: false (nothing written)
/// for any other.
pub fn keccak_bi_thash_20(out: &mut [u8], seed: &[u8], adrs: &[u8], input: &[u8]) -> bool {
    if out.len() != 20
        || seed.len() != 20
        || adrs.len() != 22
        || !matches!(input.len(), 20 | 24 | 40)
    {
        return false;
    }
    // SAFETY: the lengths the C reads and writes, checked above; out is a
    // distinct, exclusive borrow.
    unsafe {
        c_keccak_bi_thash_20(
            out.as_mut_ptr(),
            seed.as_ptr(),
            adrs.as_ptr(),
            input.as_ptr(),
            input.len(),
        )
    };
    true
}
