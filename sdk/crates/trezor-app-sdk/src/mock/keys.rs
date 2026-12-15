//! Keys of the mock seed, derived as Core's keychain derives them.
//!
//! - BIP-32 / SLIP-10 nodes on all four curves, as `trezor-crypto`'s
//!   `bip32.c`: retry on an invalid key, hardened-only Ed25519 and Curve25519,
//!   fingerprints over the 33-byte public key.
//! - The SLIP-21 key of address MACs, as `apps/common/address_mac.py`.

use alloc::vec::Vec;

use mock_hmac_sha256::{HMAC as HmacSha256Impl, Hash as Sha256Impl};
use mock_hmac_sha512::HMAC as HmacSha512Impl;
use mock_ripemd::{Digest, Ripemd160};

use crate::traits::crypto::{Curve, XPUB_RAW_LEN};

/// BIP-39 seed of "all all all all all all all all all all all all" with an
/// empty passphrase, the mnemonic of Trezor's device tests.
const SEED: [u8; 64] = [
    0xc7, 0x6c, 0x4a, 0xc4, 0xf4, 0xe4, 0xa0, 0x0d, 0x6b, 0x27, 0x4d, 0x5c, 0x39, 0xc7, 0x00, 0xbb,
    0x4a, 0x7d, 0xdc, 0x04, 0xfb, 0xc6, 0xf7, 0x8e, 0x85, 0xca, 0x75, 0x00, 0x7b, 0x5b, 0x49, 0x5f,
    0x74, 0xa9, 0x04, 0x3e, 0xeb, 0x77, 0xbd, 0xd5, 0x3a, 0xa6, 0xfc, 0x3a, 0x0e, 0x31, 0x46, 0x22,
    0x70, 0x31, 0x6f, 0xa0, 0x4b, 0x8c, 0x19, 0x11, 0x4c, 0x87, 0x98, 0x70, 0x6c, 0xd0, 0x2a, 0xc8,
];

const HARDENED: u32 = 0x8000_0000;

/// SLIP-25 paths, which Core never derives for apps.
const SLIP25_PURPOSE: u32 = 10025 | HARDENED;

macro_rules! weierstrass {
    ($name:ident, $krate:ident) => {
        mod $name {
            use $krate::elliptic_curve::ff::PrimeField;
            use $krate::elliptic_curve::sec1::ToSec1Point;
            use $krate::{FieldBytes, NonZeroScalar, Scalar, SecretKey};

            /// `il + key` modulo the curve order, or `None` if `il` isn't
            /// below the order or the sum is zero.
            pub fn add(il: &[u8; 32], key: &[u8; 32]) -> Option<[u8; 32]> {
                let il = Option::<Scalar>::from(Scalar::from_repr(FieldBytes::from(*il)))?;
                let key = Option::<Scalar>::from(Scalar::from_repr(FieldBytes::from(*key)))?;
                let sum = Option::<NonZeroScalar>::from(NonZeroScalar::new(il + key))?;
                Some(sum.to_repr().into())
            }

            /// Whether `key` is a private key: nonzero and below the order.
            pub fn is_valid(key: &[u8; 32]) -> bool {
                SecretKey::from_bytes(&FieldBytes::from(*key)).is_ok()
            }

            /// The compressed public key of `key`.
            pub fn public_key(key: &[u8; 32]) -> Option<[u8; 33]> {
                let key = SecretKey::from_bytes(&FieldBytes::from(*key)).ok()?;
                key.public_key()
                    .to_sec1_point(true)
                    .as_bytes()
                    .try_into()
                    .ok()
            }
        }
    };
}

weierstrass!(secp256k1, mock_k256);
weierstrass!(nist256p1, mock_p256);

/// Child key addition of a short Weierstrass curve.
type AddFn = fn(&[u8; 32], &[u8; 32]) -> Option<[u8; 32]>;

fn hmac_sha512(key: &[u8], data: &[u8]) -> [u8; 64] {
    HmacSha512Impl::mac(data, key)
}

fn split(i: &[u8; 64]) -> ([u8; 32], [u8; 32]) {
    let (left, right) = i.split_at(32);
    let mut il = [0; 32];
    let mut ir = [0; 32];
    il.copy_from_slice(left);
    ir.copy_from_slice(right);
    (il, ir)
}

/// [`Curve`], which isn't `Copy`.
#[derive(Clone, Copy)]
enum KeyCurve {
    Secp256k1,
    Nist256p1,
    Ed25519,
    Curve25519,
}

/// A node derived from the mock seed.
pub(super) struct Node {
    curve: KeyCurve,
    /// The node's private key.
    pub private_key: [u8; 32],
    chain_code: [u8; 32],
    depth: u8,
    parent_fingerprint: u32,
    child_num: u32,
}

impl Node {
    /// The node at `path` on `curve`, or `None` where Core fails to derive
    /// it: a SLIP-25 path, a non-hardened Ed25519 or Curve25519 index, or a
    /// path deeper than 255.
    pub fn derive(curve: Curve, path: &[u32]) -> Option<Self> {
        if path.first() == Some(&SLIP25_PURPOSE) {
            return None;
        }
        let (curve, seed_key): (_, &[u8]) = match curve {
            Curve::Secp256k1 => (KeyCurve::Secp256k1, b"Bitcoin seed"),
            Curve::Nist256p1 => (KeyCurve::Nist256p1, b"Nist256p1 seed"),
            Curve::Ed25519 => (KeyCurve::Ed25519, b"ed25519 seed"),
            Curve::Curve25519 => (KeyCurve::Curve25519, b"curve25519 seed"),
        };
        let is_valid = |i: &[u8; 64]| match curve {
            KeyCurve::Secp256k1 => secp256k1::is_valid(&split(i).0),
            KeyCurve::Nist256p1 => nist256p1::is_valid(&split(i).0),
            KeyCurve::Ed25519 | KeyCurve::Curve25519 => true,
        };
        let mut i = hmac_sha512(seed_key, &SEED);
        // SLIP-10: rehash until the master key is valid on the curve
        while !is_valid(&i) {
            i = hmac_sha512(seed_key, &i);
        }
        let (private_key, chain_code) = split(&i);
        let mut node = Self {
            curve,
            private_key,
            chain_code,
            depth: 0,
            parent_fingerprint: 0,
            child_num: 0,
        };
        for &index in path {
            node = node.child(index)?;
        }
        Some(node)
    }

    fn child(&self, index: u32) -> Option<Self> {
        let add: Option<AddFn> = match self.curve {
            KeyCurve::Secp256k1 => Some(secp256k1::add),
            KeyCurve::Nist256p1 => Some(nist256p1::add),
            KeyCurve::Ed25519 | KeyCurve::Curve25519 => None,
        };
        let mut data = [0u8; 37];
        if index & HARDENED != 0 {
            data[1..33].copy_from_slice(&self.private_key);
        } else if add.is_some() {
            data[..33].copy_from_slice(&self.public_key()?);
        } else {
            // SLIP-10 has no non-hardened Ed25519 or Curve25519 derivation
            return None;
        }
        data[33..].copy_from_slice(&index.to_be_bytes());
        let mut i = hmac_sha512(&self.chain_code, &data);
        let private_key = match add {
            Some(add) => loop {
                let (il, ir) = split(&i);
                if let Some(key) = add(&il, &self.private_key) {
                    break key;
                }
                // SLIP-10: an invalid key derives again from 0x01 || IR || index
                data[0] = 1;
                data[1..33].copy_from_slice(&ir);
                i = hmac_sha512(&self.chain_code, &data);
            },
            None => split(&i).0,
        };
        Some(Self {
            curve: self.curve,
            private_key,
            chain_code: split(&i).1,
            depth: self.depth.checked_add(1)?,
            parent_fingerprint: self.fingerprint()?,
            child_num: index,
        })
    }

    /// The 33-byte public key, as `HDNode.public_key()`: compressed SEC1, or
    /// 0x00 and the key for Ed25519 and Curve25519.
    pub fn public_key(&self) -> Option<[u8; 33]> {
        let raw = match self.curve {
            KeyCurve::Secp256k1 => return secp256k1::public_key(&self.private_key),
            KeyCurve::Nist256p1 => return nist256p1::public_key(&self.private_key),
            KeyCurve::Ed25519 => mock_ed25519::SigningKey::from_bytes(&self.private_key)
                .verifying_key()
                .to_bytes(),
            KeyCurve::Curve25519 => {
                mock_curve25519::montgomery::MontgomeryPoint::mul_base_clamped(self.private_key)
                    .to_bytes()
            }
        };
        let mut public_key = [0u8; 33];
        public_key[1..].copy_from_slice(&raw);
        Some(public_key)
    }

    fn fingerprint(&self) -> Option<u32> {
        let hash = Ripemd160::digest(Sha256Impl::hash(&self.public_key()?));
        let (first, _) = hash.split_first_chunk::<4>()?;
        Some(u32::from_be_bytes(*first))
    }

    /// The node as Core's `get_public_node` returns it: depth, parent
    /// fingerprint, child number, chain code and public key.
    pub fn xpub_raw(&self) -> Option<[u8; XPUB_RAW_LEN]> {
        let mut raw = [0u8; XPUB_RAW_LEN];
        raw[0] = self.depth;
        raw[1..5].copy_from_slice(&self.parent_fingerprint.to_be_bytes());
        raw[5..9].copy_from_slice(&self.child_num.to_be_bytes());
        raw[9..41].copy_from_slice(&self.chain_code);
        raw[41..].copy_from_slice(&self.public_key()?);
        Some(raw)
    }
}

fn write_compact_size(out: &mut Vec<u8>, n: usize) {
    match n {
        0..0xfd => out.push(n as u8),
        0xfd..=0xffff => {
            out.push(0xfd);
            out.extend_from_slice(&(n as u16).to_le_bytes());
        }
        _ => match u32::try_from(n) {
            Ok(n) => {
                out.push(0xfe);
                out.extend_from_slice(&n.to_le_bytes());
            }
            Err(_) => {
                out.push(0xff);
                out.extend_from_slice(&(n as u64).to_le_bytes());
            }
        },
    }
}

/// The MAC of `address` of the coin `slip44` at `address_n`, as Core's
/// `get_address_mac`.
pub(super) fn address_mac(address_n: &[u32], address: &str, slip44: u32) -> [u8; 32] {
    // SLIP-21 key m/"SLIP-0024"/"Address MAC key"
    let mut node = hmac_sha512(b"Symmetric key seed", &SEED);
    for label in [&b"SLIP-0024"[..], b"Address MAC key"] {
        let mut data = Vec::with_capacity(1 + label.len());
        data.push(0);
        data.extend_from_slice(label);
        node = hmac_sha512(&node[..32], &data);
    }
    let mut message = Vec::new();
    message.extend_from_slice(&slip44.to_le_bytes());
    write_compact_size(&mut message, address_n.len());
    for index in address_n {
        message.extend_from_slice(&index.to_le_bytes());
    }
    write_compact_size(&mut message, address.len());
    message.extend_from_slice(address.as_bytes());
    HmacSha256Impl::mac(&message, &node[32..])
}
