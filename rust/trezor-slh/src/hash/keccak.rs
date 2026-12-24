//! Keccak-f\[1600\] and an in-place sponge (SHAKE256, SHAKE128, Keccak-256 by
//! rate and padding byte).

// With `extern-primitives` the permutation is the image's.
#![cfg_attr(slh_extern_keccak, allow(dead_code))]

use crate::util::wipe_words;

const RC: [u64; 24] = [
    0x0000000000000001,
    0x0000000000008082,
    0x800000000000808a,
    0x8000000080008000,
    0x000000000000808b,
    0x0000000080000001,
    0x8000000080008081,
    0x8000000000008009,
    0x000000000000008a,
    0x0000000000000088,
    0x0000000080008009,
    0x000000008000000a,
    0x000000008000808b,
    0x800000000000008b,
    0x8000000000008089,
    0x8000000000008003,
    0x8000000000008002,
    0x8000000000000080,
    0x000000000000800a,
    0x800000008000000a,
    0x8000000080008081,
    0x8000000000008080,
    0x0000000080000001,
    0x8000000080008008,
];

// rho offsets and pi lane order along the pi cycle starting at lane 1.
const RHO: [u32; 24] = [
    1, 3, 6, 10, 15, 21, 28, 36, 45, 55, 2, 14, 27, 41, 56, 8, 25, 43, 62, 18, 39, 61, 20, 44,
];
const PI: [usize; 24] = [
    10, 7, 11, 17, 18, 3, 5, 16, 8, 21, 24, 4, 15, 23, 19, 13, 12, 2, 20, 14, 22, 9, 6, 1,
];

/// Keccak-f\[1600\] on 25 little-endian lanes: the image's
/// (`extern-primitives`).
#[cfg(slh_extern_keccak)]
#[inline]
pub fn f1600(a: &mut [u64; 25]) {
    trezor_slh_ffi::keccak_f1600(a);
}

/// Keccak-f\[1600\] on 25 little-endian lanes.
#[cfg(not(slh_extern_keccak))]
pub fn f1600(a: &mut [u64; 25]) {
    for rc in RC {
        // theta
        let mut c = [0u64; 5];
        for x in 0..5 {
            c[x] = a[x] ^ a[x + 5] ^ a[x + 10] ^ a[x + 15] ^ a[x + 20];
        }
        for x in 0..5 {
            let d = c[(x + 4) % 5] ^ c[(x + 1) % 5].rotate_left(1);
            for y in 0..5 {
                a[5 * y + x] ^= d;
            }
        }
        // rho and pi
        let mut t = a[1];
        for (&j, &r) in PI.iter().zip(&RHO) {
            let next = a[j];
            a[j] = t.rotate_left(r);
            t = next;
        }
        // chi
        for y in 0..5 {
            let row = [
                a[5 * y],
                a[5 * y + 1],
                a[5 * y + 2],
                a[5 * y + 3],
                a[5 * y + 4],
            ];
            for x in 0..5 {
                a[5 * y + x] = row[x] ^ (!row[(x + 1) % 5] & row[(x + 2) % 5]);
            }
        }
        // iota
        a[0] ^= rc;
    }
}

/// SHAKE256 / Keccak-256 rate in bytes.
pub const RATE_256: usize = 136;
/// SHAKE128 rate in bytes.
pub const RATE_128: usize = 168;
/// SHAKE domain padding byte.
pub const PAD_SHAKE: u8 = 0x1f;
/// Keccak (Ethereum) padding byte.
pub const PAD_KECCAK: u8 = 0x01;

/// A Keccak sponge: absorb, then [`Sponge::finalize`], then squeeze.
#[derive(Clone)]
pub struct Sponge {
    s: [u64; 25],
    pos: usize,
    rate: usize,
    pad: u8,
}

impl Sponge {
    /// An empty sponge of `rate` bytes and padding byte `pad`.
    #[inline]
    pub const fn new(rate: usize, pad: u8) -> Self {
        Sponge {
            s: [0; 25],
            pos: 0,
            rate,
            pad,
        }
    }

    /// SHAKE256.
    #[inline]
    pub const fn shake256() -> Self {
        Self::new(RATE_256, PAD_SHAKE)
    }

    /// Absorbs `data`.
    pub fn absorb(&mut self, mut data: &[u8]) {
        // 8 bytes at a time at any offset in the block (a lane's worth over
        // the two lanes it straddles: leanSPHINCS-160's 20-byte PK.seed
        // leaves everything after it unaligned), the rest byte by byte.
        while !data.is_empty() {
            if data.len() >= 8 && self.pos + 8 <= self.rate {
                let (lane, rest) = data.split_at(8);
                let mut b = [0u8; 8];
                b.copy_from_slice(lane);
                let v = u64::from_le_bytes(b);
                let (l, sh) = (self.pos / 8, 8 * (self.pos % 8));
                self.s[l] ^= v << sh;
                if sh != 0 {
                    // pos + 8 <= rate, so lane l + 1 is in the block.
                    self.s[l + 1] ^= v >> (64 - sh);
                }
                self.pos += 8;
                data = rest;
            } else {
                self.s[self.pos / 8] ^= u64::from(data[0]) << (8 * (self.pos % 8));
                self.pos += 1;
                data = &data[1..];
            }
            if self.pos == self.rate {
                f1600(&mut self.s);
                self.pos = 0;
            }
        }
    }

    /// Pads and permutes; squeezing starts at the first byte.
    pub fn finalize(&mut self) {
        self.s[self.pos / 8] ^= u64::from(self.pad) << (8 * (self.pos % 8));
        let last = self.rate - 1;
        self.s[last / 8] ^= 0x80u64 << (8 * (last % 8));
        f1600(&mut self.s);
        self.pos = 0;
    }

    /// Squeezes `out.len()` bytes (after [`Sponge::finalize`]), 8 at a time
    /// at any offset, as [`Sponge::absorb`].
    pub fn squeeze(&mut self, out: &mut [u8]) {
        let mut i = 0;
        while i < out.len() {
            if self.pos == self.rate {
                f1600(&mut self.s);
                self.pos = 0;
            }
            if out.len() - i >= 8 && self.pos + 8 <= self.rate {
                let (l, sh) = (self.pos / 8, 8 * (self.pos % 8));
                let v = if sh == 0 {
                    self.s[l]
                } else {
                    (self.s[l] >> sh) | (self.s[l + 1] << (64 - sh))
                };
                out[i..i + 8].copy_from_slice(&v.to_le_bytes());
                self.pos += 8;
                i += 8;
            } else {
                out[i] = (self.s[self.pos / 8] >> (8 * (self.pos % 8))) as u8;
                self.pos += 1;
                i += 1;
            }
        }
    }

    /// Zeroes the state.
    pub fn wipe(&mut self) {
        wipe_words(&mut self.s);
        self.pos = 0;
    }
}

/// Keccak-256 (padding 0x01) of the concatenated parts.
pub fn keccak256(parts: &[&[u8]], out: &mut [u8; 32]) {
    let mut k = Sponge::new(RATE_256, PAD_KECCAK);
    for p in parts {
        k.absorb(p);
    }
    k.finalize();
    k.squeeze(out);
    k.wipe();
}

/// SHAKE256 of the concatenated parts, `out.len()` bytes.
pub fn shake256(parts: &[&[u8]], out: &mut [u8]) {
    let mut k = Sponge::shake256();
    for p in parts {
        k.absorb(p);
    }
    k.finalize();
    k.squeeze(out);
    k.wipe();
}
