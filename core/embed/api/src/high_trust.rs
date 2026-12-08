//! Implements [`trezor_app_sdk::traits::high_trust`]'s `TrezorApiHighTrustV1`,
//! which `crate::v1` hands to high-trust apps only.
//!
//! An app can call these functions without it, so the check that matters is
//! in Core, which serves private nodes and random bytes only to high-trust
//! apps.

use stabby::slice::{Slice, SliceMut};
use trezor_app_sdk::traits::crypto::{CryptoError, Curve};
use trezor_app_sdk::traits::high_trust::{TrezorApiHighTrustV1, XPRV_RAW_LEN};
use trezor_app_sdk::traits::util::ServiceResult;

pub struct TrezorApiHighTrustV1Impl;

impl TrezorApiHighTrustV1 for TrezorApiHighTrustV1Impl {
    extern "C" fn get_private_node<'a>(
        &self,
        curve: Curve,
        address_n: Slice<'a, u32>,
    ) -> ServiceResult<[u8; XPRV_RAW_LEN], CryptoError> {
        crate::crypto::get_private_node(curve, address_n.as_slice()).into()
    }

    extern "C" fn fill_random_buffer<'a>(
        &self,
        mut buffer: SliceMut<'a, u8>,
    ) -> ServiceResult<(), CryptoError> {
        crate::crypto::fill_random_buffer(&mut buffer).into()
    }
}
