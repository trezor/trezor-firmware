//! SHA-256: the compression (unrolled in the fast build, a rolled loop with
//! `small`) and a streaming hash that can start from a midstate.

// With `extern-primitives` the compression is the image's.
#![cfg_attr(slh_extern_sha256, allow(dead_code))]

#[cfg(not(all(slh_extern_sha256, slh_extern_hmac)))]
use crate::util::wipe;
#[cfg(not(slh_extern_sha256))]
use crate::util::wipe_words;

/// The SHA-256 initial hash value.
pub const IV: [u32; 8] = [
    0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
];

const K: [u32; 64] = [
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
];

/// K as four 16-word groups, one per pass of the unrolled rounds.
#[cfg(not(slh_small))]
const K4: [[u32; 16]; 4] = {
    let mut o = [[0; 16]; 4];
    let mut i = 0;
    while i < 64 {
        o[i / 16][i % 16] = K[i];
        i += 1;
    }
    o
};

#[inline(always)]
fn bsig0(x: u32) -> u32 {
    x.rotate_right(2) ^ x.rotate_right(13) ^ x.rotate_right(22)
}
#[inline(always)]
fn bsig1(x: u32) -> u32 {
    x.rotate_right(6) ^ x.rotate_right(11) ^ x.rotate_right(25)
}
#[inline(always)]
fn ssig0(x: u32) -> u32 {
    x.rotate_right(7) ^ x.rotate_right(18) ^ (x >> 3)
}
#[inline(always)]
fn ssig1(x: u32) -> u32 {
    x.rotate_right(17) ^ x.rotate_right(19) ^ (x >> 10)
}
#[inline(always)]
fn ch(x: u32, y: u32, z: u32) -> u32 {
    z ^ (x & (y ^ z))
}
#[inline(always)]
fn maj(x: u32, y: u32, z: u32) -> u32 {
    (x & y) | (z & (x | y))
}

#[inline(always)]
fn load_block(block: &[u8; 64]) -> [u32; 16] {
    let mut w = [0u32; 16];
    for (wi, c) in w.iter_mut().zip(block.chunks_exact(4)) {
        *wi = u32::from_be_bytes([c[0], c[1], c[2], c[3]]);
    }
    w
}

/// One SHA-256 compression of `block` into `state`.
///
/// Fast build: 16 rounds unrolled with a rolling 16-word schedule and a
/// 3-pass loop for the rest (as sha2-opt).
#[cfg(all(not(slh_small), not(slh_extern_sha256)))]
pub fn compress(state: &mut [u32; 8], block: &[u8; 64]) {
    let mut w = load_block(block);
    let [mut a, mut b, mut c, mut d, mut e, mut f, mut g, mut h] = *state;

    macro_rules! round {
        ($a:ident, $b:ident, $c:ident, $d:ident, $e:ident, $f:ident, $g:ident, $h:ident,
         $i:expr, $k:expr) => {{
            let t1 = $h
                .wrapping_add(bsig1($e))
                .wrapping_add(ch($e, $f, $g))
                .wrapping_add($k[$i])
                .wrapping_add(w[$i]);
            $d = $d.wrapping_add(t1);
            $h = t1.wrapping_add(bsig0($a)).wrapping_add(maj($a, $b, $c));
        }};
    }
    macro_rules! rounds16 {
        ($k:expr) => {{
            round!(a, b, c, d, e, f, g, h, 0, $k);
            round!(h, a, b, c, d, e, f, g, 1, $k);
            round!(g, h, a, b, c, d, e, f, 2, $k);
            round!(f, g, h, a, b, c, d, e, 3, $k);
            round!(e, f, g, h, a, b, c, d, 4, $k);
            round!(d, e, f, g, h, a, b, c, 5, $k);
            round!(c, d, e, f, g, h, a, b, 6, $k);
            round!(b, c, d, e, f, g, h, a, 7, $k);
            round!(a, b, c, d, e, f, g, h, 8, $k);
            round!(h, a, b, c, d, e, f, g, 9, $k);
            round!(g, h, a, b, c, d, e, f, 10, $k);
            round!(f, g, h, a, b, c, d, e, 11, $k);
            round!(e, f, g, h, a, b, c, d, 12, $k);
            round!(d, e, f, g, h, a, b, c, 13, $k);
            round!(c, d, e, f, g, h, a, b, 14, $k);
            round!(b, c, d, e, f, g, h, a, 15, $k);
        }};
    }

    rounds16!(K4[0]);
    for k in &K4[1..] {
        for i in 0..16 {
            w[i] = w[i]
                .wrapping_add(ssig1(w[(i + 14) & 15]))
                .wrapping_add(w[(i + 9) & 15])
                .wrapping_add(ssig0(w[(i + 1) & 15]));
        }
        rounds16!(k);
    }
    for (s, v) in state.iter_mut().zip([a, b, c, d, e, f, g, h]) {
        *s = s.wrapping_add(v);
    }
}

/// One SHA-256 compression of `block` into `state`: the rolled loop.
#[cfg(all(slh_small, not(slh_extern_sha256)))]
pub fn compress(state: &mut [u32; 8], block: &[u8; 64]) {
    let mut w = load_block(block);
    let [mut a, mut b, mut c, mut d, mut e, mut f, mut g, mut h] = *state;
    for (i, k) in K.iter().enumerate() {
        let j = i & 15;
        if i >= 16 {
            w[j] = w[j]
                .wrapping_add(ssig1(w[(j + 14) & 15]))
                .wrapping_add(w[(j + 9) & 15])
                .wrapping_add(ssig0(w[(j + 1) & 15]));
        }
        let t1 = h
            .wrapping_add(bsig1(e))
            .wrapping_add(ch(e, f, g))
            .wrapping_add(*k)
            .wrapping_add(w[j]);
        let t2 = bsig0(a).wrapping_add(maj(a, b, c));
        h = g;
        g = f;
        f = e;
        e = d.wrapping_add(t1);
        d = c;
        c = b;
        b = a;
        a = t1.wrapping_add(t2);
    }
    for (x, v) in state.iter_mut().zip([a, b, c, d, e, f, g, h]) {
        *x = x.wrapping_add(v);
    }
}

/// One SHA-256 compression of `block` into `state`: the image's
/// (`extern-primitives`).
#[cfg(slh_extern_sha256)]
#[inline]
pub fn compress(state: &mut [u32; 8], block: &[u8; 64]) {
    trezor_slh_ffi::sha256_compress(state, block);
}

/// The first `out.len()` (at most 32) bytes of the big-endian state.
#[inline]
pub fn output(h: &[u32; 8], out: &mut [u8]) {
    for (c, w) in out.chunks_mut(4).zip(h) {
        let b = w.to_be_bytes();
        c.copy_from_slice(&b[..c.len()]);
    }
}

/// A streaming SHA-256, possibly started from a midstate: the image's
/// (`extern-primitives`: trezor-crypto's context and its sha256_Init,
/// _Update and _Final, so no buffering or padding code here).
#[cfg(slh_extern_sha256)]
#[derive(Clone)]
pub struct Sha256(trezor_slh_ffi::Sha256Ctx);

#[cfg(slh_extern_sha256)]
impl Sha256 {
    /// All zero: a placeholder for constants (an inactive session), never
    /// hashed with. `new` and `from_midstate` call the image here and are
    /// not const.
    pub const ZERO: Self = Sha256(trezor_slh_ffi::Sha256Ctx::ZERO);

    /// A fresh hash.
    #[inline]
    pub fn new() -> Self {
        Sha256(trezor_slh_ffi::Sha256Ctx::new())
    }

    /// A hash whose first `bytes` bytes (a multiple of 64) are already
    /// compressed into `h`.
    #[inline]
    pub fn from_midstate(h: [u32; 8], bytes: u64) -> Self {
        Sha256(trezor_slh_ffi::Sha256Ctx::from_midstate(&h, bytes))
    }

    /// Absorbs `data`.
    #[inline]
    pub fn update(&mut self, data: &[u8]) {
        self.0.update(data);
    }

    /// Bytes absorbed so far, a starting midstate's included.
    #[inline]
    pub fn absorbed(&self) -> u64 {
        self.0.absorbed()
    }

    /// Pads and writes the first `out.len()` (at most 32) digest bytes;
    /// the state is zeroed.
    #[inline]
    pub fn finalize_into(&mut self, out: &mut [u8]) {
        if let Ok(out) = <&mut [u8; 32]>::try_from(&mut *out) {
            self.0.finalize(out);
        } else {
            let mut d = [0u8; 32];
            self.0.finalize(&mut d);
            let l = out.len().min(32);
            out[..l].copy_from_slice(&d[..l]);
        }
    }

    /// SHA-256 of `data`.
    #[inline]
    pub fn digest(data: &[u8]) -> [u8; 32] {
        trezor_slh_ffi::Sha256Ctx::digest(data)
    }

    /// Zeroes the state.
    #[inline]
    pub fn wipe(&mut self) {
        self.0.wipe();
    }
}

/// A streaming SHA-256, possibly started from a midstate.
#[cfg(not(slh_extern_sha256))]
#[derive(Clone)]
pub struct Sha256 {
    h: [u32; 8],
    buf: [u8; 64],
    /// Bytes hashed so far, including those the starting midstate stands
    /// for.
    len: u64,
}

impl Default for Sha256 {
    fn default() -> Self {
        Self::new()
    }
}

#[cfg(not(slh_extern_sha256))]
impl Sha256 {
    /// A fresh hash.
    #[inline]
    pub const fn new() -> Self {
        Self::from_midstate(IV, 0)
    }

    /// All zero: a placeholder for constants (an inactive session), never
    /// hashed with.
    pub const ZERO: Self = Self::from_midstate([0; 8], 0);

    /// A hash whose first `bytes` bytes (a multiple of 64) are already
    /// compressed into `h`.
    #[inline]
    pub const fn from_midstate(h: [u32; 8], bytes: u64) -> Self {
        Sha256 {
            h,
            buf: [0; 64],
            len: bytes,
        }
    }

    /// Absorbs `data`.
    pub fn update(&mut self, mut data: &[u8]) {
        let used = (self.len % 64) as usize;
        self.len += data.len() as u64;
        if used != 0 {
            let take = (64 - used).min(data.len());
            self.buf[used..used + take].copy_from_slice(&data[..take]);
            data = &data[take..];
            if used + take < 64 {
                return;
            }
            compress(&mut self.h, &self.buf);
        }
        while let Some((block, rest)) = data.split_first_chunk::<64>() {
            compress(&mut self.h, block);
            data = rest;
        }
        self.buf[..data.len()].copy_from_slice(data);
    }

    /// Bytes absorbed so far, a starting midstate's included.
    #[inline]
    pub fn absorbed(&self) -> u64 {
        self.len
    }

    /// Pads and writes the first `out.len()` (at most 32) digest bytes.
    pub fn finalize_into(&mut self, out: &mut [u8]) {
        let bits = self.len.wrapping_mul(8);
        let mut used = (self.len % 64) as usize;
        self.buf[used] = 0x80;
        used += 1;
        if used > 56 {
            self.buf[used..].fill(0);
            compress(&mut self.h, &self.buf);
            used = 0;
        }
        self.buf[used..56].fill(0);
        self.buf[56..].copy_from_slice(&bits.to_be_bytes());
        compress(&mut self.h, &self.buf);
        output(&self.h, out);
    }

    /// SHA-256 of `data`.
    pub fn digest(data: &[u8]) -> [u8; 32] {
        let mut s = Sha256::new();
        s.update(data);
        let mut out = [0; 32];
        s.finalize_into(&mut out);
        out
    }

    /// Zeroes the state.
    pub fn wipe(&mut self) {
        wipe_words(&mut self.h);
        wipe(&mut self.buf);
        self.len = 0;
    }
}

/// HMAC-SHA-256 over the concatenated parts: the image's
/// (SLH_RUST_EXTERN_HMAC; trezor-crypto's hmac_sha256_Init, _Update and
/// _Final).
#[cfg(slh_extern_hmac)]
#[inline]
pub fn hmac_sha256(key: &[u8], parts: &[&[u8]], out: &mut [u8; 32]) {
    trezor_slh_ffi::hmac_sha256(key, parts, out);
}

/// HMAC-SHA-256 with a key of at most 64 bytes over the concatenated parts.
#[cfg(not(slh_extern_hmac))]
pub fn hmac_sha256(key: &[u8], parts: &[&[u8]], out: &mut [u8; 32]) {
    let mut pad = [0x36u8; 64];
    for (x, k) in pad.iter_mut().zip(key) {
        *x ^= k;
    }
    let mut inner = [0u8; 32];
    let mut h = Sha256::new();
    h.update(&pad);
    for part in parts {
        h.update(part);
    }
    h.finalize_into(&mut inner);
    for x in pad.iter_mut() {
        *x ^= 0x36 ^ 0x5c;
    }
    h = Sha256::new();
    h.update(&pad);
    h.update(&inner);
    h.finalize_into(out);
    h.wipe();
    wipe(&mut pad);
    wipe(&mut inner);
}
