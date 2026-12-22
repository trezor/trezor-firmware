//! FIPS 205 addresses (ADRS) in the backend's byte layout, so setting a field
//! is one store and hashing it is one copy. FIPS 205 defines both layouts:
//!
//! - compressed, 22 B (SHA-2): layer 1 | tree 8 | type 1 | w1 w2 w3 4
//! - full, 32 B (SHAKE):       layer 4 | tree 12 | type 4 | w1 w2 w3 4
//!
//! The full layout exists only in a build with a backend that hashes it
//! (`shake`, `leansphincs128`): without one, every offset below is a constant.

/// Address byte layout of a backend.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum AdrsLayout {
    /// ADRSc, 22 bytes (SLH-DSA-SHA2).
    Compressed,
    /// The full 32-byte address (SLH-DSA-SHAKE, leanSPHINCS-128).
    #[cfg(any(feature = "shake", slh_leansphincs128))]
    Full,
}

impl AdrsLayout {
    /// Bytes of an address in this layout.
    #[allow(clippy::len_without_is_empty)]
    pub const fn len(self) -> usize {
        match self {
            AdrsLayout::Compressed => 22,
            #[cfg(any(feature = "shake", slh_leansphincs128))]
            AdrsLayout::Full => 32,
        }
    }
}

/// FIPS 205 address types.
pub mod types {
    /// WOTS chain hash.
    pub const WOTS_HASH: u32 = 0;
    /// WOTS public key compression (T_len).
    pub const WOTS_PK: u32 = 1;
    /// Hypertree node.
    pub const TREE: u32 = 2;
    /// FORS tree node or leaf.
    pub const FORS_TREE: u32 = 3;
    /// FORS roots compression (T_k).
    pub const FORS_ROOTS: u32 = 4;
    /// WOTS secret derivation.
    pub const WOTS_PRF: u32 = 5;
    /// FORS secret derivation.
    pub const FORS_PRF: u32 = 6;
    /// WOTS+C encoding (beyond FIPS 205: leanSPHINCS, the drafts).
    pub const WOTSC_ENCODE: u32 = 7;
    /// Surrogate siblings of pruned levels (word 3 = the level).
    pub const SURROGATE: u32 = 8;
    /// Message digest of a backend without a FIPS 205 message hash.
    pub const MSG_DIGEST: u32 = 10;
    /// Message randomizer of a backend without a FIPS 205 message hash.
    pub const MSG_RANDOM: u32 = 11;
}

/// An address, stored as the bytes the backend hashes.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub struct Adrs {
    b: [u8; 32],
    #[cfg(any(feature = "shake", slh_leansphincs128))]
    full: bool,
}

impl Adrs {
    /// A zero address in `layout`.
    #[inline]
    pub const fn new(layout: AdrsLayout) -> Self {
        #[cfg(not(any(feature = "shake", slh_leansphincs128)))]
        let AdrsLayout::Compressed = layout;
        Adrs {
            b: [0; 32],
            #[cfg(any(feature = "shake", slh_leansphincs128))]
            full: matches!(layout, AdrsLayout::Full),
        }
    }

    /// A zero address in `backend`'s layout (a build with one layout does
    /// not ask it).
    #[inline]
    pub fn of<B: crate::hash::Backend + ?Sized>(backend: &B) -> Self {
        #[cfg(any(feature = "shake", slh_leansphincs128))]
        return Adrs::new(backend.adrs_layout());
        #[cfg(not(any(feature = "shake", slh_leansphincs128)))]
        {
            let _ = backend;
            Adrs::new(AdrsLayout::Compressed)
        }
    }

    /// Whether the layout is the full one.
    #[inline(always)]
    const fn full(&self) -> bool {
        #[cfg(any(feature = "shake", slh_leansphincs128))]
        return self.full;
        #[cfg(not(any(feature = "shake", slh_leansphincs128)))]
        false
    }

    /// Bytes of the address (22 or 32).
    #[inline]
    #[allow(clippy::len_without_is_empty)]
    pub const fn len(&self) -> usize {
        if self.full() { 32 } else { 22 }
    }

    /// The address as hashed.
    #[inline]
    pub fn bytes(&self) -> &[u8] {
        &self.b[..self.len()]
    }

    /// The address in its 32-byte buffer, zero past `len()` (word-wise
    /// access, as the HASH peripheral backend writes it).
    #[inline]
    pub fn raw(&self) -> &[u8; 32] {
        &self.b
    }

    /// Sets the layer address.
    #[inline]
    pub fn set_layer(&mut self, layer: u32) {
        if self.full() {
            self.b[..4].copy_from_slice(&layer.to_be_bytes());
        } else {
            self.b[0] = layer as u8;
        }
    }

    /// Sets the tree address (its low 64 bits; the full layout's upper 32
    /// stay zero).
    #[inline]
    pub fn set_tree(&mut self, tree: u64) {
        let o = if self.full() { 8 } else { 1 };
        self.b[o..o + 8].copy_from_slice(&tree.to_be_bytes());
    }

    /// Sets the type and clears words 1 to 3.
    #[inline]
    pub fn set_type(&mut self, t: u32) {
        let w = if self.full() {
            self.b[16..20].copy_from_slice(&t.to_be_bytes());
            20
        } else {
            self.b[9] = t as u8;
            10
        };
        self.b[w..w + 12].fill(0);
    }

    /// Sets word 1 (key pair), 2 (chain / tree height) or 3 (hash / tree
    /// index).
    #[inline]
    pub fn set_word(&mut self, word: usize, v: u32) {
        let o = self.len() - 4 * (4 - word);
        self.b[o..o + 4].copy_from_slice(&v.to_be_bytes());
    }
}
