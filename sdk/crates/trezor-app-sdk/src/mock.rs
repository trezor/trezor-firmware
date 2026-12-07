//! Core's services on the host, for unit tests (`test` feature). Never enable
//! it in an app build.
//!
//! Call [`sdk_init`] at the start of each test that uses the SDK. Its panics
//! are deliberate: a test that misuses or exceeds the mocks should fail
//! loudly. The mock behaves as follows:
//!
//! - Crypto works like Core's, on the keys of the device tests' seed ("all all
//!   all all all all all all all all all all"), through third-party crates.
//! - Time is simulated: `systick_ms` starts at 0 and only `sleep` advances
//!   it.
//! - Calls that need the host fail. The UI answers every call with the stop
//!   signal, as Core does once it has asked the app to stop.
//! - Exiting the app panics.

use core::sync::atomic::{AtomicU32, Ordering};
use std::alloc::{GlobalAlloc, System};

use mock_ed25519::{
    Signature as Ed25519Signature, Signer, SigningKey as Ed25519SigningKey, Verifier,
    VerifyingKey as Ed25519VerifyingKey,
};
use mock_hmac_sha256::{HMAC as HMAC256_impl, Hash as Sha256_impl};
use mock_hmac_sha512::{HMAC as HMAC512_impl, Hash as Sha512_impl};
use mock_sha3::digest::FixedOutput;
use mock_sha3::{
    Digest, Keccak256 as Keccak256_impl, Keccak512 as Keccak512_impl, Sha3_256 as Sha3_256_impl,
    Sha3_512 as Sha3_512_impl,
};
use stabby::boxed::{Box, BoxedSlice};
use stabby::slice::Slice;
use stabby::str::Str;

use crate::traits::ApiVariant;
use crate::traits::allocator::{FfiLayout, GlobalAllocatorV1, GlobalAllocatorV1Vtable};
use crate::traits::crypto::{
    BoxedHasher, CanonicalSig, CryptoError, CryptoV1, CryptoV1Vtable, Curve, EcdsaCurve, Hasher,
    HashingAlgorithm, HmacAlgorithm, RecoverableSignature, XPUB_RAW_LEN,
};
use crate::traits::syslog::{
    LogCallbackDyn as _, LogCallbackRef, LogLevel, LogRecord, SyslogV1, SyslogV1Vtable,
};
use crate::traits::trezor_v1::{TrezorApiV1, TrezorApiV1Struct, TrezorApiV1Vtable};
use crate::traits::ui::{ProgressV1, TrezorUiEnumV1, TrezorUiResultV1, UiV1, UiV1Vtable};
use crate::traits::util::{CoreServiceError, FastResult, ServiceResult};
use crate::traits::wire::{FailureKind, WireMessage, WireV1, WireV1Vtable};

mod ecdsa;
mod keys;
#[cfg(test)]
mod tests;

use keys::{Node, address_mac};

// ============================================================================
// Dummy implementation of the stable ABI, for host-based unit tests.
// ============================================================================

/// What Core reports for a call it can't serve, e.g. a failed derivation.
fn call_failed<T, E>() -> ServiceResult<T, E> {
    FastResult::Err(CoreServiceError::ServiceCallFailed)
}

/// The mock's clock: only `sleep` advances it, wrapping like the device's
/// 32-bit millisecond counter.
static CLOCK_MS: AtomicU32 = AtomicU32::new(0);

struct DummyApi;

impl TrezorApiV1 for DummyApi {
    extern "C" fn system_exit(&self) -> ! {
        panic!("app called system_exit")
    }

    extern "C" fn system_exit_error<'a>(
        &self,
        title: Str<'a>,
        message: Str<'a>,
        _footer: Str<'a>,
    ) -> ! {
        panic!(
            "app called system_exit_error: {} / {}",
            title.as_str(),
            message.as_str()
        )
    }

    extern "C" fn system_exit_fatal<'a>(&self, message: Str<'a>, file: Str<'a>, line: u32) -> ! {
        panic!(
            "app called system_exit_fatal: {} at {}:{}",
            message.as_str(),
            file.as_str(),
            line
        )
    }

    extern "C" fn systick_ms(&self) -> u32 {
        CLOCK_MS.load(Ordering::Relaxed)
    }

    extern "C" fn sleep(&self, timeout_ms: u32) {
        CLOCK_MS.fetch_add(timeout_ms, Ordering::Relaxed);
    }

    extern "C" fn get_high_trust(
        &self,
    ) -> stabby::option::Option<crate::traits::high_trust::TrezorApiHighTrustV1Ref<'static>> {
        // the mock app isn't high-trust
        None.into()
    }
}

struct DummyAllocator;

// SAFETY: forwards to `std::alloc::System`, a real, correct allocator.
unsafe impl GlobalAllocatorV1 for DummyAllocator {
    unsafe extern "C" fn alloc(&self, layout: FfiLayout) -> *mut u8 {
        unsafe { System.alloc(layout.into()) }
    }

    unsafe extern "C" fn dealloc(&self, ptr: *mut u8, layout: FfiLayout) {
        unsafe { System.dealloc(ptr, layout.into()) }
    }

    unsafe extern "C" fn alloc_zeroed(&self, layout: FfiLayout) -> *mut u8 {
        unsafe { System.alloc_zeroed(layout.into()) }
    }

    unsafe extern "C" fn realloc(
        &self,
        ptr: *mut u8,
        layout: FfiLayout,
        new_size: usize,
    ) -> *mut u8 {
        unsafe { System.realloc(ptr, layout.into(), new_size) }
    }
}

struct DummyCrypto;

impl CryptoV1 for DummyCrypto {
    extern "C" fn get_hasher(&self, algorithm: HashingAlgorithm) -> BoxedHasher {
        match algorithm {
            HashingAlgorithm::Sha256 => Box::new(Sha256::new(None)).into(),
            HashingAlgorithm::Sha512 => Box::new(Sha512::new(None)).into(),
            HashingAlgorithm::Sha3_256 => Box::new(Sha3_256::new(None)).into(),
            HashingAlgorithm::Keccak256 => Box::new(Keccak256::new(None)).into(),
            HashingAlgorithm::Sha3_512 => Box::new(Sha3_512::new(None)).into(),
            HashingAlgorithm::Keccak512 => Box::new(Keccak512::new(None)).into(),
        }
    }

    extern "C" fn get_hmac<'a>(&self, algorithm: HmacAlgorithm, key: Slice<'a, u8>) -> BoxedHasher {
        match algorithm {
            HmacAlgorithm::Sha256 => Box::new(HmacSha256::new(key.as_slice(), None)).into(),
            HmacAlgorithm::Sha512 => Box::new(HmacSha512::new(key.as_slice(), None)).into(),
        }
    }

    extern "C" fn get_public_node<'a>(
        &self,
        curve: Curve,
        address_n: Slice<'a, u32>,
    ) -> ServiceResult<[u8; XPUB_RAW_LEN], CryptoError> {
        match Node::derive(curve, address_n.as_slice()).and_then(|node| node.xpub_raw()) {
            Some(raw) => FastResult::Ok(raw),
            None => call_failed(),
        }
    }

    extern "C" fn ecdsa_sign_digest<'a>(
        &self,
        curve: EcdsaCurve,
        address_n: Slice<'a, u32>,
        digest: &'a [u8; 32],
        canonical: CanonicalSig,
    ) -> ServiceResult<RecoverableSignature, CryptoError> {
        match sign_digest(curve, address_n.as_slice(), digest, canonical) {
            Some(signature) => FastResult::Ok(signature),
            None => call_failed(),
        }
    }

    extern "C" fn ed25519_sign<'a>(
        &self,
        address_n: Slice<'a, u32>,
        message: Slice<'a, u8>,
    ) -> ServiceResult<[u8; 64], CryptoError> {
        match Node::derive(Curve::Ed25519, address_n.as_slice()) {
            Some(node) => FastResult::Ok(
                Ed25519SigningKey::from_bytes(&node.private_key)
                    .sign(message.as_slice())
                    .to_bytes(),
            ),
            None => call_failed(),
        }
    }

    extern "C" fn check_address_mac<'a>(
        &self,
        address_n: Slice<'a, u32>,
        mac: &'a [u8; 32],
        address: Str<'a>,
        slip44: u32,
    ) -> ServiceResult<(), CryptoError> {
        // Core reports a wrong MAC as a failed call
        if address_mac(address_n.as_slice(), address.as_str(), slip44) == *mac {
            FastResult::Ok(())
        } else {
            call_failed()
        }
    }

    extern "C" fn get_address_mac<'a>(
        &self,
        address_n: Slice<'a, u32>,
        address: Str<'a>,
        slip44: u32,
    ) -> ServiceResult<[u8; 32], CryptoError> {
        FastResult::Ok(address_mac(address_n.as_slice(), address.as_str(), slip44))
    }

    extern "C" fn ecdsa_verify_digest<'a>(
        &self,
        curve: EcdsaCurve,
        public_key: Slice<'a, u8>,
        signature: Slice<'a, u8>,
        digest: Slice<'a, u8>,
    ) -> FastResult<(), CryptoError> {
        let public_key = public_key.as_slice();
        // compressed (0x02/0x03) or uncompressed (0x04) SEC1 key
        match public_key.first() {
            Some(0x02 | 0x03) if public_key.len() == 33 => {}
            Some(0x04) if public_key.len() == 65 => {}
            _ => return FastResult::Err(CryptoError::InvalidEncoding),
        }
        let (Ok(signature), Ok(digest)) = (
            <&[u8; 64]>::try_from(signature.as_slice()),
            <&[u8; 32]>::try_from(digest.as_slice()),
        ) else {
            return FastResult::Err(CryptoError::InvalidEncoding);
        };
        if ecdsa::verify(curve, public_key, signature, digest) {
            FastResult::Ok(())
        } else {
            FastResult::Err(CryptoError::InvalidSignature)
        }
    }

    extern "C" fn ecdsa_recover_pubkey<'a>(
        &self,
        curve: EcdsaCurve,
        signature: Slice<'a, u8>,
        digest: Slice<'a, u8>,
    ) -> FastResult<stabby::boxed::BoxedSlice<u8>, CryptoError> {
        // the recovery id (0 to 3) and `r || s`
        let Some((&recid, rs)) = signature.as_slice().split_first() else {
            return FastResult::Err(CryptoError::InvalidEncoding);
        };
        let (Ok(rs), Ok(digest)) = (
            <&[u8; 64]>::try_from(rs),
            <&[u8; 32]>::try_from(digest.as_slice()),
        ) else {
            return FastResult::Err(CryptoError::InvalidEncoding);
        };
        if recid > 3 {
            return FastResult::Err(CryptoError::InvalidEncoding);
        }
        match ecdsa::recover(curve, rs, recid, digest) {
            Some(public_key) => FastResult::Ok(BoxedSlice::from(&public_key[..])),
            None => FastResult::Err(CryptoError::InvalidSignature),
        }
    }

    extern "C" fn ecdsa_uncompress_pubkey(
        &self,
        curve: EcdsaCurve,
        public_key: &[u8; 33],
    ) -> FastResult<[u8; 65], CryptoError> {
        match ecdsa::uncompress(curve, public_key) {
            Some(public_key) => FastResult::Ok(public_key),
            None => FastResult::Err(CryptoError::InvalidPublicKey),
        }
    }

    extern "C" fn ed25519_verify<'a>(
        &self,
        public_key: Slice<'a, u8>,
        signature: Slice<'a, u8>,
        message: Slice<'a, u8>,
    ) -> FastResult<(), CryptoError> {
        let Ok(public_key) = <&[u8; 32]>::try_from(public_key.as_slice()) else {
            return FastResult::Err(CryptoError::InvalidPublicKey);
        };
        let Ok(signature) = <&[u8; 64]>::try_from(signature.as_slice()) else {
            return FastResult::Err(CryptoError::InvalidEncoding);
        };
        let verified = Ed25519VerifyingKey::from_bytes(public_key).is_ok_and(|key| {
            key.verify(message.as_slice(), &Ed25519Signature::from_bytes(signature))
                .is_ok()
        });
        if verified {
            FastResult::Ok(())
        } else {
            FastResult::Err(CryptoError::InvalidSignature)
        }
    }

    extern "C" fn base58_encode<'a>(&self, data: Slice<'a, u8>) -> stabby::string::String {
        mock_bs58::encode(data.as_slice())
            .into_string()
            .as_str()
            .into()
    }

    extern "C" fn base58_decode<'a>(
        &self,
        data: Str<'a>,
    ) -> FastResult<stabby::boxed::BoxedSlice<u8>, CryptoError> {
        match mock_bs58::decode(data.as_str()).into_vec() {
            Ok(bytes) => FastResult::Ok(BoxedSlice::from(&bytes[..])),
            Err(_) => FastResult::Err(CryptoError::InvalidEncoding),
        }
    }

    extern "C" fn base58check_encode<'a>(&self, data: Slice<'a, u8>) -> stabby::string::String {
        let mut bytes = data.as_slice().to_vec();
        bytes.extend_from_slice(&base58_checksum(data.as_slice()));
        mock_bs58::encode(bytes).into_string().as_str().into()
    }

    extern "C" fn base58check_decode<'a>(
        &self,
        data: Str<'a>,
    ) -> FastResult<stabby::boxed::BoxedSlice<u8>, CryptoError> {
        let Ok(bytes) = mock_bs58::decode(data.as_str()).into_vec() else {
            return FastResult::Err(CryptoError::InvalidEncoding);
        };
        match bytes.split_last_chunk::<4>() {
            Some((payload, checksum)) if base58_checksum(payload) == *checksum => {
                FastResult::Ok(BoxedSlice::from(payload))
            }
            _ => FastResult::Err(CryptoError::InvalidEncoding),
        }
    }
}

/// Signs `digest` with the key at `address_n` like Core.
fn sign_digest(
    curve: EcdsaCurve,
    address_n: &[u32],
    digest: &[u8; 32],
    canonical: CanonicalSig,
) -> Option<RecoverableSignature> {
    let key_curve = match curve {
        EcdsaCurve::Secp256k1 => Curve::Secp256k1,
        EcdsaCurve::Nist256p1 => Curve::Nist256p1,
    };
    let is_secp256k1 = matches!(curve, EcdsaCurve::Secp256k1);
    let node = Node::derive(key_curve, address_n)?;
    let (rs, recid) = ecdsa::sign(curve, &node.private_key, digest)?;
    match canonical {
        CanonicalSig::Any => {}
        // Core signs Ethereum's on secp256k1 only. On a recovery id of 2 or 3
        // (x >= n, never seen in practice) trezor-crypto retries with the next
        // RFC 6979 nonce, which the ecdsa crate doesn't offer.
        CanonicalSig::Ethereum if is_secp256k1 && recid < 2 => {}
        CanonicalSig::Ethereum => return None,
    }
    Some(RecoverableSignature {
        signature: rs,
        recovery_id: recid,
    })
}

/// The first 4 bytes of the double SHA-256 of `data`.
fn base58_checksum(data: &[u8]) -> [u8; 4] {
    let hash = Sha256_impl::hash(&Sha256_impl::hash(data));
    [hash[0], hash[1], hash[2], hash[3]]
}

struct DummySyslog;

impl LogRecord for DummySyslog {
    extern "C" fn write<'a>(&self, string: Str<'a>) -> FastResult<(), ()> {
        print!("{}", string.as_str());
        Ok(()).into()
    }
}

impl SyslogV1 for DummySyslog {
    extern "C" fn log_simple<'a>(&self, _level: LogLevel, message: Str<'a>) {
        println!("{}", message.as_str());
    }

    extern "C" fn log<'a>(&self, _level: LogLevel, callback: LogCallbackRef<'a>) {
        callback.call(self.into());
        println!();
    }
}

struct DummyWire;

impl WireV1 for DummyWire {
    extern "C" fn wire_receive(&self, _timeout_ms: u32) -> ServiceResult<WireMessage> {
        Err(CoreServiceError::Timeout).into()
    }

    extern "C" fn wire_send<'a>(&self, _id: u16, _data: Slice<'a, u8>) -> ServiceResult<()> {
        Err(CoreServiceError::ServiceCallFailed).into()
    }

    extern "C" fn wire_error<'a>(
        &self,
        _kind: FailureKind,
        _message: Str<'a>,
    ) -> ServiceResult<()> {
        Err(CoreServiceError::ServiceCallFailed).into()
    }
}

/// Stub — Core has asked the app to stop: every UI call answers with the stop
/// signal, as it would once a stop is pending.
struct DummyUi;

impl UiV1 for DummyUi {
    extern "C" fn ui_call_v1<'a>(
        &self,
        _request: TrezorUiEnumV1<'a>,
    ) -> ServiceResult<TrezorUiResultV1> {
        Err(CoreServiceError::StopApplication).into()
    }

    extern "C" fn progress_v1<'a>(&self, _progress: ProgressV1<'a>) -> ServiceResult<()> {
        Err(CoreServiceError::StopApplication).into()
    }
}

static DUMMY_API: TrezorApiV1Struct = TrezorApiV1Struct {
    api: stabby::dynref_static!(DummyApi as TrezorApiV1Vtable),
    allocator: stabby::dynref_static!(DummyAllocator as GlobalAllocatorV1Vtable),
    crypto: stabby::dynref_static!(DummyCrypto as CryptoV1Vtable),
    syslog: stabby::dynref_static!(DummySyslog as SyslogV1Vtable),
    wire: stabby::dynref_static!(DummyWire as WireV1Vtable),
    ui: stabby::dynref_static!(DummyUi as UiV1Vtable),
};

extern "C" fn dummy_api_getter(version: u32) -> ApiVariant {
    match version {
        1 => ApiVariant::V1(&DUMMY_API),
        _ => panic!("unsupported API version: {version}"),
    }
}

/// Installs the mock as Core's services. Without it, an SDK call panics with
/// "API not initialized"; calling it again changes nothing.
///
/// # Example
///
/// ```
/// use trezor_app_sdk::crypto::{self, HasherExt, HashingAlgorithm};
///
/// // at the start of each test
/// trezor_app_sdk::mock::sdk_init();
///
/// let mut hasher = crypto::get_hasher(HashingAlgorithm::Sha256);
/// hasher.update(b"data");
/// assert_eq!(hasher.finalize().as_ref().len(), 32);
/// ```
pub fn sdk_init() {
    crate::app_runtime::init(dummy_api_getter);
}

// ============================================================================
// Functional hash / HMAC implementations (via third-party crates)
// ============================================================================
//
// All structs below delegate to real software implementations and produce
// correct cryptographic output. They are safe to use in unit tests that
// need to verify hash or HMAC correctness.

// Sha functions

/// **Functional** — delegates to `mock_hmac_sha256::Hash` (software SHA-256).
#[doc(hidden)]
pub struct Sha256 {
    ctx: Sha256_impl,
}

impl Sha256 {
    /// A hasher fed with `data`, if given.
    pub fn new(data: Option<&[u8]>) -> Self {
        let ctx = Sha256_impl::new();
        let mut hasher = Self { ctx };
        if let Some(data) = data {
            hasher.ctx.update(data);
        }
        hasher
    }

    /// Returns the digest.
    pub fn digest(&mut self) -> [u8; 32] {
        self.ctx.finalize()
    }
}

impl Hasher for Sha256 {
    extern "C" fn update<'a>(&mut self, input: Slice<'a, u8>) {
        self.ctx.update(input.as_slice());
    }

    extern "C" fn finalize(&mut self) -> BoxedSlice<u8> {
        BoxedSlice::from(&self.ctx.finalize()[..])
    }
}

/// **Functional** — delegates to `mock_hmac_sha512::Hash` (software SHA-512).
#[doc(hidden)]
pub struct Sha512 {
    ctx: Sha512_impl,
}

impl Sha512 {
    /// A hasher fed with `data`, if given.
    pub fn new(data: Option<&[u8]>) -> Self {
        let ctx = Sha512_impl::new();
        let mut hasher = Self { ctx };
        if let Some(data) = data {
            hasher.ctx.update(data);
        }
        hasher
    }

    /// Returns the digest.
    pub fn digest(&mut self) -> [u8; 64] {
        self.ctx.finalize()
    }
}

impl Hasher for Sha512 {
    extern "C" fn update<'a>(&mut self, input: Slice<'a, u8>) {
        self.ctx.update(input.as_slice());
    }

    extern "C" fn finalize(&mut self) -> BoxedSlice<u8> {
        BoxedSlice::from(&self.digest()[..])
    }
}
// Sha3 functions

/// **Functional** — delegates to `mock_sha3::Keccak256` (software Keccak-256).
#[doc(hidden)]
pub struct Keccak256 {
    ctx: Keccak256_impl,
}

impl Keccak256 {
    /// A hasher fed with `data`, if given.
    pub fn new(data: Option<&[u8]>) -> Self {
        let ctx = Keccak256_impl::new();
        let mut hasher = Self { ctx };
        if let Some(data) = data {
            hasher.ctx.update(data);
        }
        hasher
    }

    /// Returns the digest.
    pub fn digest(&mut self) -> [u8; 32] {
        let mut out = [0u8; 32];
        out.copy_from_slice(self.ctx.clone().finalize_fixed().as_slice());
        out
    }
}

impl Hasher for Keccak256 {
    extern "C" fn update<'a>(&mut self, input: Slice<'a, u8>) {
        self.ctx.update(input.as_slice());
    }

    extern "C" fn finalize(&mut self) -> BoxedSlice<u8> {
        BoxedSlice::from(&self.digest()[..])
    }
}

/// **Functional** — delegates to `mock_sha3::Sha3_256` (software SHA3-256).
#[doc(hidden)]
pub struct Sha3_256 {
    ctx: Sha3_256_impl,
}

impl Sha3_256 {
    /// A hasher fed with `data`, if given.
    pub fn new(data: Option<&[u8]>) -> Self {
        let ctx = Sha3_256_impl::new();
        let mut hasher = Self { ctx };
        if let Some(data) = data {
            hasher.ctx.update(data);
        }
        hasher
    }

    /// Returns the digest.
    pub fn digest(&mut self) -> [u8; 32] {
        let mut out = [0u8; 32];
        out.copy_from_slice(self.ctx.clone().finalize_fixed().as_slice());
        out
    }
}

impl Hasher for Sha3_256 {
    extern "C" fn update<'a>(&mut self, input: Slice<'a, u8>) {
        self.ctx.update(input.as_slice());
    }

    extern "C" fn finalize(&mut self) -> BoxedSlice<u8> {
        BoxedSlice::from(&self.digest()[..])
    }
}

/// **Functional** — delegates to `mock_sha3::Keccak512` (software Keccak-512).
#[doc(hidden)]
pub struct Keccak512 {
    ctx: Keccak512_impl,
}

impl Keccak512 {
    /// A hasher fed with `data`, if given.
    pub fn new(data: Option<&[u8]>) -> Self {
        let ctx = Keccak512_impl::new();
        let mut hasher = Self { ctx };
        if let Some(data) = data {
            hasher.ctx.update(data);
        }
        hasher
    }

    /// Returns the digest.
    pub fn digest(&mut self) -> [u8; 64] {
        let mut out = [0u8; 64];
        out.copy_from_slice(self.ctx.clone().finalize_fixed().as_slice());
        out
    }
}

impl Hasher for Keccak512 {
    extern "C" fn update<'a>(&mut self, input: Slice<'a, u8>) {
        self.ctx.update(input.as_slice());
    }

    extern "C" fn finalize(&mut self) -> BoxedSlice<u8> {
        BoxedSlice::from(&self.digest()[..])
    }
}

/// **Functional** — delegates to `mock_sha3::Sha3_512` (software SHA3-512).
#[doc(hidden)]
pub struct Sha3_512 {
    ctx: Sha3_512_impl,
}

impl Sha3_512 {
    /// A hasher fed with `data`, if given.
    pub fn new(data: Option<&[u8]>) -> Self {
        let ctx = Sha3_512_impl::new();
        let mut hasher = Self { ctx };
        if let Some(data) = data {
            hasher.ctx.update(data);
        }
        hasher
    }

    /// Returns the digest.
    pub fn digest(&mut self) -> [u8; 64] {
        let mut out = [0u8; 64];
        out.copy_from_slice(self.ctx.clone().finalize_fixed().as_slice());
        out
    }
}

impl Hasher for Sha3_512 {
    extern "C" fn update<'a>(&mut self, input: Slice<'a, u8>) {
        self.ctx.update(input.as_slice());
    }

    extern "C" fn finalize(&mut self) -> BoxedSlice<u8> {
        BoxedSlice::from(&self.digest()[..])
    }
}

// HMAC functions

/// **Functional** — delegates to `mock_hmac_sha256::HMAC` (software HMAC-SHA-256).
#[doc(hidden)]
pub struct HmacSha256 {
    ctx: HMAC256_impl,
}

impl HmacSha256 {
    /// An HMAC keyed with `key`, fed with `data`, if given.
    pub fn new(key: &[u8], data: Option<&[u8]>) -> Self {
        let ctx = HMAC256_impl::new(key);
        let mut hasher = Self { ctx };
        if let Some(data) = data {
            hasher.ctx.update(data);
        }
        hasher
    }

    /// Returns the digest.
    pub fn digest(&mut self) -> [u8; 32] {
        let mut out = [0u8; 32];
        out.copy_from_slice(self.ctx.clone().finalize().as_slice());
        out
    }
}

impl Hasher for HmacSha256 {
    extern "C" fn update<'a>(&mut self, input: Slice<'a, u8>) {
        self.ctx.update(input.as_slice());
    }

    extern "C" fn finalize(&mut self) -> BoxedSlice<u8> {
        BoxedSlice::from(&self.digest()[..])
    }
}

/// **Functional** — delegates to `mock_hmac_sha512::HMAC` (software HMAC-SHA-512).
///
/// Unlike the other mocks here, `hmac_sha512::HMAC` isn't `Clone`, and its
/// `finalize` consumes `self` — so this wraps it in an `Option`, taken on
/// [`Self::digest`] (which the [`Hasher`] impl below then calls at most once,
/// per the same "finalize just once" contract [`Hasher::finalize`] documents).
#[doc(hidden)]
pub struct HmacSha512 {
    ctx: Option<HMAC512_impl>,
}

impl HmacSha512 {
    /// An HMAC keyed with `key`, fed with `data`, if given.
    pub fn new(key: &[u8], data: Option<&[u8]>) -> Self {
        let mut ctx = HMAC512_impl::new(key);
        if let Some(data) = data {
            ctx.update(data);
        }
        Self { ctx: Some(ctx) }
    }

    /// Feeds more input into the HMAC.
    pub fn update(&mut self, data: &[u8]) {
        self.ctx
            .as_mut()
            .expect("HmacSha512 has been finalized")
            .update(data);
    }

    /// Returns the digest. Call it once.
    pub fn digest(&mut self) -> [u8; 64] {
        self.ctx
            .take()
            .expect("HmacSha512 has been finalized")
            .finalize()
    }
}

impl Hasher for HmacSha512 {
    extern "C" fn update<'a>(&mut self, input: Slice<'a, u8>) {
        HmacSha512::update(self, input.as_slice());
    }

    extern "C" fn finalize(&mut self) -> BoxedSlice<u8> {
        BoxedSlice::from(&self.digest()[..])
    }
}
