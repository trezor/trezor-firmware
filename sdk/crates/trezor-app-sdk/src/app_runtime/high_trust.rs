//! Private keys and randomness, for apps signed into ring 0 or 1 (`high_trust`
//! feature).
//!
//! Core stops any other app that calls these functions, and so does the
//! `mock`: the examples only compile.

use crate::app_runtime::{get_api_or_die, system_exit_fatal};
use crate::traits::crypto::Curve;
use crate::traits::high_trust::{
    TrezorApiHighTrustV1Dyn as _, TrezorApiHighTrustV1Ref, XPRV_RAW_LEN,
};
use crate::traits::trezor_v1::TrezorApiV1Dyn as _;
use crate::{Error, IntoAppResult, Result, ResultExt};

/// The high-trust API; stops the app if Core doesn't trust it with it.
fn get_high_trust_or_die() -> TrezorApiHighTrustV1Ref<'static> {
    match Option::from(get_api_or_die().api.get_high_trust()) {
        Some(high_trust) => high_trust,
        None => system_exit_fatal("App is not high-trust", file!(), line!()),
    }
}

/// The node at `address_n` on `curve` with its private key. Core allows only
/// the curves and paths in the app's manifest.
///
/// # Example
///
/// ```no_run
/// use trezor_app_sdk::crypto::Curve;
/// use trezor_app_sdk::high_trust;
///
/// let path = [0x8000_002c, 0x8000_003c, 0x8000_0000, 0, 0];
/// let node = high_trust::get_private_node(Curve::Secp256k1, &path)?;
/// let private_key: &[u8; 32] = &node.private_key;
/// # Ok::<(), trezor_app_sdk::Error>(())
/// ```
pub fn get_private_node(curve: Curve, address_n: &[u32]) -> Result<PrivateNode> {
    let mut raw = get_high_trust_or_die()
        .get_private_node(curve, address_n.into())
        .into_app_result()
        .c()?;
    let node = PrivateNode::from_raw(&raw);
    zeroize(&mut raw);
    node.ok_or(Error::ServiceError)
}

/// Fills `buffer` with random bytes from Core's RNG.
///
/// # Example
///
/// ```no_run
/// let mut nonce = [0; 32];
/// trezor_app_sdk::high_trust::fill_random_buffer(&mut nonce)?;
/// # Ok::<(), trezor_app_sdk::Error>(())
/// ```
pub fn fill_random_buffer(buffer: &mut [u8]) -> Result<()> {
    get_high_trust_or_die()
        .fill_random_buffer(buffer.into())
        .into_app_result()
        .c()
}

/// A derived node with its private key, see [`get_private_node`]. The chain
/// code and the key are zeroed on drop.
pub struct PrivateNode {
    /// Depth in the derivation tree, 0 for the master node.
    pub depth: u8,
    /// Fingerprint of the parent node.
    pub fingerprint: u32,
    /// Index within the parent; hardened indices have the top bit set.
    pub child_num: u32,
    /// Chain code, needed to derive child keys.
    pub chain_code: [u8; 32],
    /// The private key.
    pub private_key: [u8; 32],
}

impl PrivateNode {
    /// A node from Core's raw form, `None` if it isn't one.
    fn from_raw(raw: &[u8; XPRV_RAW_LEN]) -> Option<Self> {
        let (&[depth], rest) = raw.split_first_chunk::<1>()?;
        let (fingerprint, rest) = rest.split_first_chunk::<4>()?;
        let (child_num, rest) = rest.split_first_chunk::<4>()?;
        let (chain_code, rest) = rest.split_first_chunk::<32>()?;
        // as in an xprv, the key is 0x00 and the private key
        let (&[0], private_key) = rest.split_first_chunk::<1>()? else {
            return None;
        };
        Some(Self {
            depth,
            fingerprint: u32::from_be_bytes(*fingerprint),
            child_num: u32::from_be_bytes(*child_num),
            chain_code: *chain_code,
            private_key: private_key.try_into().ok()?,
        })
    }
}

impl Drop for PrivateNode {
    fn drop(&mut self) {
        zeroize(&mut self.chain_code);
        zeroize(&mut self.private_key);
    }
}

/// Overwrites `bytes` with zeros in a way the compiler can't optimize away.
fn zeroize(bytes: &mut [u8]) {
    for byte in bytes.iter_mut() {
        // SAFETY: `byte` is a valid, aligned `&mut u8`.
        unsafe { core::ptr::write_volatile(byte, 0) };
    }
    core::sync::atomic::compiler_fence(core::sync::atomic::Ordering::SeqCst);
}

#[cfg(test)]
mod tests {
    use super::*;

    fn raw() -> [u8; XPRV_RAW_LEN] {
        let mut raw = [0u8; XPRV_RAW_LEN];
        raw[0] = 3;
        raw[1..5].copy_from_slice(&0x0102_0304u32.to_be_bytes());
        raw[5..9].copy_from_slice(&0x8000_002cu32.to_be_bytes());
        raw[9..41].fill(0xcc);
        raw[42..].fill(0xaa);
        raw
    }

    #[test]
    fn private_node_layout() {
        let node = PrivateNode::from_raw(&raw()).unwrap();
        assert_eq!(node.depth, 3);
        assert_eq!(node.fingerprint, 0x0102_0304);
        assert_eq!(node.child_num, 0x8000_002c);
        assert_eq!(node.chain_code, [0xcc; 32]);
        assert_eq!(node.private_key, [0xaa; 32]);

        // not a private key
        let mut public = raw();
        public[41] = 0x02;
        assert!(PrivateNode::from_raw(&public).is_none());
    }

    #[test]
    fn zeroize_clears() {
        let mut bytes = [0xaa; 32];
        zeroize(&mut bytes);
        assert_eq!(bytes, [0; 32]);
    }

    #[test]
    fn mock_app_is_not_high_trust() {
        crate::mock::sdk_init();
        let high_trust: Option<TrezorApiHighTrustV1Ref<'static>> =
            get_api_or_die().api.get_high_trust().into();
        assert!(high_trust.is_none());
    }
}
