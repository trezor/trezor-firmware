// SPDX-FileCopyrightText: 2026 SatoshiLabs
// SPDX-License-Identifier: LGPL-3.0-only WITH LGPL-3.0-linking-exception

//! The high-trust API: what Core hands only to apps it trusts with key
//! material and the RNG, those signed into ring 0 or 1. Apps get it from
//! [`TrezorApiV1::get_high_trust`](super::trezor_v1::TrezorApiV1::get_high_trust);
//! the app-side API is in `crate::high_trust`.

use stabby::slice::{Slice, SliceMut};

use super::crypto::{CryptoError, Curve};
use super::util::ServiceResult;

/// Length of [`TrezorApiHighTrustV1::get_private_node`]'s result: a serialized
/// xprv without its 4-byte version.
pub const XPRV_RAW_LEN: usize = 74;

#[stabby::stabby(checked)]
/// Key material and randomness for high-trust apps.
pub trait TrezorApiHighTrustV1: Send + Sync {
    /// The node at `address_n` on `curve` with its private key: depth,
    /// parent fingerprint, child number, chain code, then 0x00 and the
    /// private key. Only for the app's own paths.
    extern "C" fn get_private_node<'a>(
        &self,
        curve: Curve,
        address_n: Slice<'a, u32>,
    ) -> ServiceResult<[u8; XPRV_RAW_LEN], CryptoError>;

    /// Fills `buffer` with random bytes from Core's RNG.
    extern "C" fn fill_random_buffer<'a>(
        &self,
        buffer: SliceMut<'a, u8>,
    ) -> ServiceResult<(), CryptoError>;
}

/// The stabby vtable of [`TrezorApiHighTrustV1`].
pub type TrezorApiHighTrustV1Vtable = stabby::vtable!(TrezorApiHighTrustV1 + Send + Sync);
/// A borrowed `dyn TrezorApiHighTrustV1`.
pub type TrezorApiHighTrustV1Ref<'a> = stabby::DynRef<'a, TrezorApiHighTrustV1Vtable>;
