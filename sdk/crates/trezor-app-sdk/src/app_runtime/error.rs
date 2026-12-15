#[cfg(feature = "debug")]
use alloc::boxed::Box;

use crate::traits::crypto::CryptoError;
use crate::traits::util::{CoreServiceError, FastResult, Never, ServiceResult};
use crate::traits::wire::FailureKind;

/// The SDK's result type, with [`Error`].
pub type Result<T> = core::result::Result<T, Error>;

#[cfg_attr(any(feature = "debug", feature = "test"), derive(Debug))]
/// Errors of the SDK and of the app's own code.
///
/// [`Error::send_to_host`] reports one to the host as a failure, as
/// [`wire_handler!`](crate::wire_handler) does. One returned from the app's
/// entry point ends the app: [`Error::Stopped`] quietly, any other as a fatal
/// error.
pub enum Error {
    /// A call to Core failed, or Core refused it, such as for a path the
    /// manifest does not allow or a wrong address MAC.
    ServiceError,
    /// The request's data is invalid; the text says why.
    DataError(&'static str),
    /// The person cancelled the action.
    Cancelled,
    /// A message could not be decoded.
    InvalidMessage,
    /// A parameter can't be passed to the SDK function, e.g. a value out of range.
    InvalidArgument,
    /// A value is invalid; the text says why.
    ValueError(&'static str),
    /// Core asked the app to stop. Pass it up to the entry point, never to
    /// the host.
    Stopped,
    #[cfg(feature = "debug")]
    /// Another error with the source location where it was propagated, see
    /// [`ResultExt::c`].
    Context {
        /// Source file of the location.
        file: &'static str,
        /// Line of the location.
        line: u32,
        /// The wrapped error.
        source: Box<Error>,
    },
}

impl Error {
    /// The failure type reported to the host.
    ///
    /// # Example
    ///
    /// ```
    /// use trezor_app_sdk::{Error, FailureKind};
    ///
    /// assert!(Error::Cancelled.kind() == FailureKind::ActionCancelled);
    /// ```
    pub fn kind(&self) -> FailureKind {
        match self {
            Self::ServiceError => FailureKind::ProcessError,
            Self::DataError(_) => FailureKind::DataError,
            Self::Cancelled => FailureKind::ActionCancelled,
            Self::InvalidMessage => FailureKind::DataError,
            Self::InvalidArgument => FailureKind::DataError,
            Self::ValueError(_) => FailureKind::DataError,
            // never reaches the host: the app exits instead
            Self::Stopped => FailureKind::ProcessError,
            #[cfg(feature = "debug")]
            Self::Context { source, .. } => source.kind(),
        }
    }

    /// The message reported to the host; tells apart variants of the same
    /// [`kind`](Error::kind).
    ///
    /// # Example
    ///
    /// ```
    /// use trezor_app_sdk::Error;
    ///
    /// assert_eq!(Error::DataError("amount too large").message(), "amount too large");
    /// ```
    pub fn message(&self) -> &'static str {
        match self {
            Self::ServiceError => "service error",
            Self::InvalidMessage => "invalid message",
            Self::InvalidArgument => "invalid argument",
            Self::DataError(msg) => msg,
            Self::ValueError(msg) => msg,
            Self::Cancelled => "cancelled",
            Self::Stopped => "stopped",
            #[cfg(feature = "debug")]
            Self::Context { source, .. } => source.message(),
        }
    }

    /// Logs this error and reports it to the host as a failure of
    /// [`kind`](Error::kind) with [`message`](Error::message).
    ///
    /// # Example
    ///
    /// ```
    /// use trezor_app_sdk::{Error, Result};
    ///
    /// fn finish(result: Result<()>) -> Result<()> {
    ///     match result {
    ///         Err(e) if !e.is_stopped() => e.send_to_host(),
    ///         other => other,
    ///     }
    /// }
    /// # trezor_app_sdk::mock::sdk_init();
    /// # assert!(finish(Err(Error::Stopped)).unwrap_err().is_stopped());
    /// ```
    pub fn send_to_host(&self) -> Result<()> {
        crate::error!("{}", self);
        crate::wire::wire_error(self.kind(), self.message())
    }

    /// Whether Core asked the app to stop, see [`Error::Stopped`].
    ///
    /// # Example
    ///
    /// ```
    /// use trezor_app_sdk::Error;
    ///
    /// assert!(!Error::Cancelled.is_stopped());
    /// ```
    pub fn is_stopped(&self) -> bool {
        match self {
            Self::Stopped => true,
            #[cfg(feature = "debug")]
            Self::Context { source, .. } => source.is_stopped(),
            _ => false,
        }
    }

    /// The variant's name, for logging.
    ///
    /// # Example
    ///
    /// ```
    /// use trezor_app_sdk::Error;
    ///
    /// assert_eq!(Error::ValueError("negative fee").error_type(), "ValueError");
    /// ```
    pub fn error_type(&self) -> &'static str {
        match self {
            Self::ServiceError => "ServiceError",
            Self::DataError(_) => "DataError",
            Self::Cancelled => "Cancelled",
            Self::InvalidMessage => "InvalidMessage",
            Self::InvalidArgument => "InvalidArgument",
            Self::ValueError(_) => "ValueError",
            Self::Stopped => "Stopped",
            #[cfg(feature = "debug")]
            Self::Context { source, .. } => source.error_type(),
        }
    }

    #[cfg(feature = "debug")]
    /// Wraps the error with the source location `loc`.
    #[doc(hidden)]
    pub fn c_at(self, loc: &'static core::panic::Location<'static>) -> Self {
        Error::Context {
            file: loc.file(),
            line: loc.line(),
            source: Box::new(self),
        }
    }

    #[cfg(feature = "debug")]
    /// The wrapped error, if this is a [`Error::Context`].
    pub fn source(&self) -> Option<&Error> {
        match self {
            Error::Context { source, .. } => Some(source),
            _ => None,
        }
    }
}

impl CryptoError {
    /// Returns a static human-readable description of the error.
    pub fn message(&self) -> &'static str {
        match self {
            Self::InvalidPublicKey => "invalid public key",
            Self::InvalidSignature => "invalid signature",
            Self::InvalidEncoding => "invalid encoding",
        }
    }
}

impl<E> CoreServiceError<E> {
    /// Keeps the system errors, for services without errors of their own.
    pub(crate) fn system<F>(self) -> CoreServiceError<F> {
        match self {
            Self::ServiceError(_) | Self::ServiceCallFailed => CoreServiceError::ServiceCallFailed,
            Self::Timeout => CoreServiceError::Timeout,
            Self::StopApplication => CoreServiceError::StopApplication,
        }
    }
}

/// Splits a [`ServiceResult`] into its service-specific outcome and the
/// system errors, so the caller can match on the former and `?` the latter.
#[doc(hidden)]
pub trait ServiceResultExt<T, E> {
    /// Splits into the service's own result and the system errors.
    fn split_service_error(
        self,
    ) -> core::result::Result<core::result::Result<T, E>, CoreServiceError<Never>>;
}

impl<T, E> ServiceResultExt<T, E> for ServiceResult<T, E> {
    fn split_service_error(
        self,
    ) -> core::result::Result<core::result::Result<T, E>, CoreServiceError<Never>> {
        match self {
            FastResult::Ok(t) => Ok(Ok(t)),
            FastResult::Err(CoreServiceError::ServiceError(e)) => Ok(Err(e)),
            FastResult::Err(CoreServiceError::Timeout) => Err(CoreServiceError::Timeout),
            FastResult::Err(CoreServiceError::ServiceCallFailed) => {
                Err(CoreServiceError::ServiceCallFailed)
            }
            FastResult::Err(CoreServiceError::StopApplication) => {
                Err(CoreServiceError::StopApplication)
            }
        }
    }
}

impl From<CoreServiceError<Never>> for Error {
    fn from(error: CoreServiceError<Never>) -> Self {
        match error {
            // `Never` can't be constructed outside this crate, and this crate
            // never constructs it
            CoreServiceError::ServiceError(_) => unreachable!(),
            CoreServiceError::StopApplication => Error::Stopped,
            // details are in Core's log
            CoreServiceError::Timeout | CoreServiceError::ServiceCallFailed => Error::ServiceError,
        }
    }
}

impl From<CryptoError> for Error {
    fn from(error: CryptoError) -> Self {
        Error::DataError(error.message())
    }
}

impl From<CoreServiceError<CryptoError>> for Error {
    fn from(error: CoreServiceError<CryptoError>) -> Self {
        match error {
            CoreServiceError::ServiceError(e) => e.into(),
            e => e.system::<Never>().into(),
        }
    }
}

/// Converts the stable-ABI [`FastResult`] a [`WireV1`](crate::traits::wire::WireV1)/
/// [`CryptoV1`](crate::traits::crypto::CryptoV1)/[`UiV1`](crate::traits::ui::UiV1)
/// call returns into this crate's own [`Result`].
#[doc(hidden)]
pub trait IntoAppResult<T> {
    /// Converts into the SDK's [`Result`].
    fn into_app_result(self) -> Result<T>;
}

impl<T, E> IntoAppResult<T> for FastResult<T, E>
where
    Error: From<E>,
{
    fn into_app_result(self) -> Result<T> {
        self.into_result().map_err(Into::into)
    }
}

#[cfg(feature = "debug")]
impl ufmt::uDisplay for Error {
    fn fmt<W>(&self, f: &mut ufmt::Formatter<'_, W>) -> core::result::Result<(), W::Error>
    where
        W: ufmt::uWrite + ?Sized,
    {
        match self {
            Error::Context { file, line, .. } => {
                ufmt::uwrite!(f, "Context Error at\nLocation: {}:{}", file, line)?;
            }
            _ => {
                ufmt::uwrite!(f, "{}: {}", self.error_type(), self.message())?;
            }
        }
        let mut source = self.source();
        while let Some(err) = source {
            match err {
                Error::Context { file, line, .. } => {
                    ufmt::uwrite!(f, "\nLocation: {}:{}", file, line)?;
                }
                _ => {
                    ufmt::uwrite!(f, "\nCaused by: {}: {}", err.error_type(), err.message())?;
                }
            }
            source = err.source();
        }

        Ok(())
    }
}

#[cfg(not(feature = "debug"))]
impl ufmt::uDisplay for Error {
    fn fmt<W>(&self, f: &mut ufmt::Formatter<'_, W>) -> core::result::Result<(), W::Error>
    where
        W: ufmt::uWrite + ?Sized,
    {
        ufmt::uwrite!(f, "{}: {}", self.error_type(), self.message())?;
        Ok(())
    }
}

/// Call-site context for an [`Error`] on its way up through `?`.
pub trait ResultExt<T> {
    /// With the `debug` feature, wraps an `Err` in [`Error::Context`] with the
    /// file and line of this call; without it, returns `self` at no cost.
    ///
    /// Each `.c()` adds one location, so call it at every `?`: the logged
    /// error then reads as a backtrace, and a `?` without it leaves a gap.
    ///
    /// ```text
    /// Context Error at
    /// Location: src/sign.rs:8
    /// Location: src/main.rs:3
    /// Caused by: InvalidMessage: invalid message
    /// ```
    ///
    /// # Example
    ///
    /// ```
    /// use trezor_app_sdk::{Error, Result, ResultExt};
    ///
    /// fn parse(data: &[u8]) -> Result<u8> {
    ///     data.first().copied().ok_or(Error::InvalidMessage)
    /// }
    ///
    /// fn handle(data: &[u8]) -> Result<u8> {
    ///     let version = parse(data).c()?;
    ///     Ok(version)
    /// }
    /// # assert_eq!(handle(&[]).unwrap_err().error_type(), "InvalidMessage");
    /// ```
    fn c(self) -> Self;
}

impl<T> ResultExt<T> for Result<T> {
    #[cfg(feature = "debug")]
    #[track_caller]
    fn c(self) -> Self {
        let loc = core::panic::Location::caller();
        self.map_err(|e| e.c_at(loc))
    }

    #[cfg(not(feature = "debug"))]
    fn c(self) -> Self {
        self
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn stop_signal_survives_conversion() {
        assert!(Error::from(CoreServiceError::<Never>::StopApplication).is_stopped());
        assert!(Error::from(CoreServiceError::<CryptoError>::StopApplication).is_stopped());
        assert!(!Error::from(CoreServiceError::<Never>::ServiceCallFailed).is_stopped());
        assert!(!Error::DataError("stopped").is_stopped());
    }

    #[test]
    fn service_errors_convert() {
        let error = Error::from(CoreServiceError::ServiceError(
            CryptoError::InvalidSignature,
        ));
        assert_eq!(error.kind(), FailureKind::DataError);
        assert_eq!(error.message(), "invalid signature");
        let error = Error::from(CoreServiceError::<CryptoError>::Timeout);
        assert_eq!(error.kind(), FailureKind::ProcessError);
    }

    #[test]
    fn split_service_error_keeps_service_errors() {
        let result: ServiceResult<(), CryptoError> = FastResult::Err(
            CoreServiceError::ServiceError(CryptoError::InvalidSignature),
        );
        assert!(matches!(
            result.split_service_error(),
            Ok(Err(CryptoError::InvalidSignature))
        ));
    }

    #[test]
    fn split_service_error_passes_system_errors() {
        let result: ServiceResult<(), CryptoError> =
            FastResult::Err(CoreServiceError::StopApplication);
        assert!(matches!(
            result.split_service_error(),
            Err(CoreServiceError::StopApplication)
        ));
    }

    #[cfg(feature = "debug")]
    #[test]
    fn stop_signal_survives_context() {
        let error = Error::from(CoreServiceError::<Never>::StopApplication)
            .c_at(core::panic::Location::caller());
        assert!(error.is_stopped());
    }
}
