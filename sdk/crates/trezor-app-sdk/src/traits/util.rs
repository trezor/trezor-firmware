// SPDX-FileCopyrightText: 2026 SatoshiLabs
// SPDX-License-Identifier: LGPL-3.0-only WITH LGPL-3.0-linking-exception

/// A stable-ABI `Result`, for calls that need no service error wrapper.
///
/// A plain `#[repr(C, u8)]` enum, used instead of `stabby::result::Result` to
/// avoid stabby's niche optimization, which makes compilation excessively slow
/// when both `T` and `E` are non-trivial.
#[stabby::stabby]
#[repr(C, u8)]
pub enum FastResult<T, E> {
    /// Success.
    Ok(T) = 0,
    /// Failure.
    Err(E) = 1,
}

impl<T, E> FastResult<T, E> {
    /// Converts into a standard [`Result`].
    pub fn into_result(self) -> Result<T, E> {
        match self {
            FastResult::Ok(t) => Result::Ok(t),
            FastResult::Err(e) => Result::Err(e),
        }
    }

    /// Borrows the value as a standard [`Result`] of references.
    pub fn as_result_ref(&self) -> Result<&T, &E> {
        match self {
            FastResult::Ok(t) => Result::Ok(t),
            FastResult::Err(e) => Result::Err(e),
        }
    }
}

impl<T, E> From<Result<T, E>> for FastResult<T, E> {
    fn from(result: Result<T, E>) -> Self {
        match result {
            Result::Ok(t) => FastResult::Ok(t),
            Result::Err(e) => FastResult::Err(e),
        }
    }
}

/// Errors that can occur while talking to a Core-provided service.
///
/// Primary error type for fallible API calls.
#[stabby::stabby]
#[repr(C, u8)]
pub enum CoreServiceError<E> {
    /// Service-specific error.
    ServiceError(E),
    /// The operation timed out while waiting for a response.
    Timeout,
    /// Failed to perform the operation.
    ///
    /// Could be an IPC failure, invalid arguments or undecodable response.
    /// Core-side logging provides details, those are not passed over the API
    /// boundary.
    ServiceCallFailed,
    /// Core requested the application to stop.
    ///
    /// This error MUST be propagated to the top-level handler and end the
    /// application event loop.
    StopApplication,
}

/// A struct that cannot be instantiated (outside of this crate).
///
/// An alternative to the `!` type, which currently cannot be represented by
/// stabby.
///
/// ```compile_fail
/// let _ = trezor_app_sdk::traits::util::Never(());
/// ```
#[stabby::stabby]
pub struct Never(());

/// Result of an API call that goes through a Core service; services without
/// errors of their own use the default [`Never`].
pub type ServiceResult<T, E = Never> = FastResult<T, CoreServiceError<E>>;

/// Longest timeout, in milliseconds, an API call accepts.
pub const TIMEOUT_MAX: u32 = u32::MAX / 2 - 1;
