//! Implements [`trezor_app_sdk::traits::high_trust`]'s `HighTrustCryptoV1`,
//! which `crate::v1` hands to every app.
//!
//! The checks are elsewhere: Core serves private nodes only to high-trust
//! apps, and the kernel lets only them use the RNG; both kill any other app.

use stabby::slice::{Slice, SliceMut};
use trezor_app_sdk::traits::crypto::{CryptoError, Curve};
use trezor_app_sdk::traits::high_trust::{HighTrustCryptoV1, XPRV_RAW_LEN};
use trezor_app_sdk::traits::util::ServiceResult;

pub struct TrezorHighTrustCryptoV1Impl;

impl HighTrustCryptoV1 for TrezorHighTrustCryptoV1Impl {
    extern "C" fn get_private_node<'a>(
        &self,
        curve: Curve,
        address_n: Slice<'a, u32>,
    ) -> ServiceResult<[u8; XPRV_RAW_LEN], CryptoError> {
        crate::crypto::get_private_node(curve, address_n.as_slice()).into()
    }

    extern "C" fn fill_random_buffer<'a>(&self, mut buffer: SliceMut<'a, u8>) {
        sys::rng::fill_buffer(&mut buffer);
    }
}
