//! BLAKE2s-256 and BLAKE2b-512 (RFC 7693): keys, personalization, and
//! states that start from a midstate (ZIP 274's seed block). BLAKE2b only
//! in a build with Bonsai; BLAKE2s also for Starknet L1's instantiation
//! (`slh_blake2s`).

// With `extern-primitives` the compression is the image's.
#![cfg_attr(slh_extern_blake2, allow(dead_code))]

use crate::util::{wipe, wipe_words};

const IV32: [u32; 8] = [
    0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
];

/// The state an unkeyed BLAKE2s-256 starts from: the IV, the parameter
/// block's first word (32 bytes out, fanout and depth 1) in its first.
#[cfg(slh_hash_blake2s)]
pub const BLAKE2S_256_START: [u32; 8] = {
    let mut h = IV32;
    h[0] ^= 0x0101_0020;
    h
};

#[cfg(slh_bonsai)]
const IV64: [u64; 8] = [
    0x6a09e667f3bcc908,
    0xbb67ae8584caa73b,
    0x3c6ef372fe94f82b,
    0xa54ff53a5f1d36f1,
    0x510e527fade682d1,
    0x9b05688c2b3e6c1f,
    0x1f83d9abfb41bd6b,
    0x5be0cd19137e2179,
];

const SIGMA: [[u8; 16]; 10] = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15],
    [14, 10, 4, 8, 9, 15, 13, 6, 1, 12, 0, 2, 11, 7, 5, 3],
    [11, 8, 12, 0, 5, 2, 15, 13, 10, 14, 3, 6, 7, 1, 9, 4],
    [7, 9, 3, 1, 13, 12, 11, 14, 2, 6, 5, 10, 4, 0, 15, 8],
    [9, 0, 5, 7, 2, 4, 10, 15, 14, 1, 11, 12, 6, 8, 3, 13],
    [2, 12, 6, 10, 0, 11, 8, 3, 4, 13, 7, 5, 15, 14, 1, 9],
    [12, 5, 1, 15, 14, 13, 4, 10, 0, 7, 6, 3, 9, 2, 8, 11],
    [13, 11, 7, 14, 12, 1, 3, 9, 5, 0, 15, 4, 8, 6, 2, 10],
    [6, 15, 14, 9, 11, 3, 0, 8, 12, 2, 13, 7, 1, 4, 10, 5],
    [10, 2, 8, 4, 7, 6, 1, 5, 15, 11, 9, 14, 3, 12, 13, 0],
];

/// G's positions in a round: the columns, then the diagonals (a rolled
/// compression).
#[cfg(any(not(slh_blake2s_unroll), all(slh_bonsai, not(slh_blake2b_unroll))))]
const QUADS: [[u8; 4]; 8] = [
    [0, 4, 8, 12],
    [1, 5, 9, 13],
    [2, 6, 10, 14],
    [3, 7, 11, 15],
    [0, 5, 10, 15],
    [1, 6, 11, 12],
    [2, 7, 8, 13],
    [3, 4, 9, 14],
];

macro_rules! blake2 {
    ($name:ident, $word:ty, $block:expr, $rounds:expr, $iv:expr, $r:expr, $compress:ident, $ffi:ident, $doc:expr, $unroll:meta) => {
        /// One compression: `t` bytes in all, `last` for the final block:
        /// the image's (`extern-primitives`).
        #[cfg(slh_extern_blake2)]
        #[inline]
        pub fn $compress(h: &mut [$word; 8], block: &[u8; $block], t: u128, last: bool) {
            trezor_slh_ffi::$ffi(h, block, t as u64, u32::from(last));
        }

        /// One compression: `t` bytes in all, `last` for the final block.
        #[cfg(not(slh_extern_blake2))]
        #[cfg_attr(slh_hot, optimize(speed))]
        pub fn $compress(h: &mut [$word; 8], block: &[u8; $block], t: u128, last: bool) {
            const W: usize = core::mem::size_of::<$word>();
            let mut m = [0 as $word; 16];
            for (x, c) in m.iter_mut().zip(block.chunks_exact(W)) {
                let mut b = [0u8; W];
                b.copy_from_slice(c);
                *x = <$word>::from_le_bytes(b);
            }
            let mut v = [0 as $word; 16];
            v[..8].copy_from_slice(h);
            v[8..].copy_from_slice(&$iv);
            v[12] ^= t as $word;
            v[13] ^= (t >> (8 * W)) as $word;
            if last {
                v[14] = !v[14];
            }
            let g = |v: &mut [$word; 16],
                     a: usize,
                     b: usize,
                     c: usize,
                     d: usize,
                     x: $word,
                     y: $word| {
                v[a] = v[a].wrapping_add(v[b]).wrapping_add(x);
                v[d] = (v[d] ^ v[a]).rotate_right($r[0]);
                v[c] = v[c].wrapping_add(v[d]);
                v[b] = (v[b] ^ v[c]).rotate_right($r[1]);
                v[a] = v[a].wrapping_add(v[b]).wrapping_add(y);
                v[d] = (v[d] ^ v[a]).rotate_right($r[2]);
                v[c] = v[c].wrapping_add(v[d]);
                v[b] = (v[b] ^ v[c]).rotate_right($r[3]);
            };
            // Rolled (`blake2s-unroll` / `blake2b-unroll` off): one G, over
            // the table of its eight positions (the columns, then the
            // diagonals); unrolled: the eight written out.
            #[cfg(not($unroll))]
            for r in 0..$rounds {
                let s = &SIGMA[if r >= 10 { r - 10 } else { r }];
                for (q, xy) in QUADS.iter().zip(s.chunks_exact(2)) {
                    let [a, b, c, d] = q.map(|i| usize::from(i) % 16);
                    let x = m[usize::from(xy[0]) % 16];
                    let y = m[usize::from(xy[1]) % 16];
                    g(&mut v, a, b, c, d, x, y);
                }
            }
            #[cfg($unroll)]
            for r in 0..$rounds {
                let s = &SIGMA[r % 10];
                let x = |i: usize| m[usize::from(s[i])];
                g(&mut v, 0, 4, 8, 12, x(0), x(1));
                g(&mut v, 1, 5, 9, 13, x(2), x(3));
                g(&mut v, 2, 6, 10, 14, x(4), x(5));
                g(&mut v, 3, 7, 11, 15, x(6), x(7));
                g(&mut v, 0, 5, 10, 15, x(8), x(9));
                g(&mut v, 1, 6, 11, 12, x(10), x(11));
                g(&mut v, 2, 7, 8, 13, x(12), x(13));
                g(&mut v, 3, 4, 9, 14, x(14), x(15));
            }
            for i in 0..8 {
                h[i] ^= v[i] ^ v[i + 8];
            }
            wipe_words(&mut m);
            wipe_words(&mut v);
        }

        #[doc = $doc]
        #[derive(Clone)]
        pub struct $name {
            h: [$word; 8],
            t: u128,
            buf: [u8; $block],
            len: usize,
            outlen: usize,
        }

        impl $name {
            /// A hash of `outlen` bytes, keyed with `key` (empty: unkeyed),
            /// personalized with `personal` (empty: none).
            pub fn new(outlen: usize, key: &[u8], personal: &[u8]) -> Self {
                const W: usize = core::mem::size_of::<$word>();
                let mut h = $iv;
                h[0] ^= 0x0101_0000 ^ ((key.len() as $word) << 8) ^ outlen as $word;
                let mut p = [0u8; 2 * W];
                p[..personal.len()].copy_from_slice(personal);
                for (i, c) in p.chunks_exact(W).enumerate() {
                    let mut b = [0u8; W];
                    b.copy_from_slice(c);
                    h[6 + i] ^= <$word>::from_le_bytes(b);
                }
                let mut s = $name {
                    h,
                    t: 0,
                    buf: [0; $block],
                    len: 0,
                    outlen,
                };
                if !key.is_empty() {
                    s.buf[..key.len()].copy_from_slice(key);
                    s.len = $block;
                }
                s
            }

            /// An unkeyed state of `outlen` bytes after `bytes` bytes (whole
            /// blocks) compressed into `h`.
            pub fn from_midstate(h: [$word; 8], bytes: u64, outlen: usize) -> Self {
                $name {
                    h,
                    t: u128::from(bytes),
                    buf: [0; $block],
                    len: 0,
                    outlen,
                }
            }

            /// The chaining value (after whole blocks only).
            pub fn state(&self) -> [$word; 8] {
                self.h
            }

            /// Absorbs `data`; the last block waits for the final flag.
            pub fn update(&mut self, mut data: &[u8]) {
                while !data.is_empty() {
                    if self.len == $block {
                        self.t += $block;
                        $compress(&mut self.h, &self.buf, self.t, false);
                        self.len = 0;
                    }
                    let take = ($block - self.len).min(data.len());
                    self.buf[self.len..self.len + take].copy_from_slice(&data[..take]);
                    self.len += take;
                    data = &data[take..];
                }
            }

            /// The first `out.len()` bytes of the digest.
            pub fn finalize_into(&mut self, out: &mut [u8]) {
                self.t += self.len as u128;
                self.buf[self.len..].fill(0);
                $compress(&mut self.h, &self.buf, self.t, true);
                let mut full = [0u8; 8 * core::mem::size_of::<$word>()];
                for (c, w) in full
                    .chunks_exact_mut(core::mem::size_of::<$word>())
                    .zip(&self.h)
                {
                    c.copy_from_slice(&w.to_le_bytes());
                }
                let l = out.len().min(self.outlen);
                out[..l].copy_from_slice(&full[..l]);
                wipe(&mut full);
            }

            /// Zeroes the state.
            pub fn wipe(&mut self) {
                wipe_words(&mut self.h);
                wipe(&mut self.buf);
                self.len = 0;
                self.t = 0;
            }
        }
    };
}

blake2!(
    Blake2s,
    u32,
    64,
    10,
    IV32,
    [16, 12, 8, 7],
    compress_s,
    blake2s_compress,
    "BLAKE2s.",
    slh_blake2s_unroll
);
#[cfg(slh_bonsai)]
blake2!(
    Blake2b,
    u64,
    128,
    12,
    IV64,
    [32, 24, 16, 63],
    compress_b,
    blake2b_compress,
    "BLAKE2b.",
    slh_blake2b_unroll
);
